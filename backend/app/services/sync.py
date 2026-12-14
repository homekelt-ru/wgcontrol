from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.crypto import decrypt_secret
from app.core.timeutil import ensure_utc, utcnow
from app.models.entities import Peer, PeerSample, Router, new_id
from app.services import audit, inventory, pool, routeros
from app.services.locks import router_lock
from app.services.peers import (
    default_comment,
    format_comment,
    generate_peer_name,
    match_remote_peer,
    parse_tag,
)
from app.services.routeros import parse_bool, parse_duration, parse_number, parse_routeros_addresses


def _empty_summary() -> dict[str, Any]:
    return {
        "imported": 0,
        "recreated": 0,
        "removed": 0,
        "updated": 0,
        "errors": [],
    }


def apply_remote_observation(
    db: Session, peer: Peer, rec: dict[str, str], now, threshold_s: int
) -> None:
    disabled = parse_bool(rec.get("disabled"))
    peer.observed_state = "disabled" if disabled else "active"

    age = parse_duration(rec.get("last-handshake"))
    rx = int(parse_number(rec.get("rx")) or 0)
    tx = int(parse_number(rec.get("tx")) or 0)

    prev_seen = ensure_utc(peer.last_seen_at)
    old_rx = int(peer.rx_bytes or 0)
    old_tx = int(peer.tx_bytes or 0)

    rx_bps = 0.0
    tx_bps = 0.0
    delta_rx = 0
    delta_tx = 0
    if prev_seen is not None:
        dt = (now - prev_seen).total_seconds()
        if dt <= 0:
            dt = 1.0
        raw_rx_delta = rx - old_rx
        raw_tx_delta = tx - old_tx
        if raw_rx_delta < 0:
            # Counter reset (router reboot/peer re-added): count current value as fresh traffic.
            delta_rx = rx
        else:
            delta_rx = raw_rx_delta
        if raw_tx_delta < 0:
            delta_tx = tx
        else:
            delta_tx = raw_tx_delta
        rx_bps = delta_rx / dt
        tx_bps = delta_tx / dt
        peer.total_rx_bytes = int(peer.total_rx_bytes or 0) + delta_rx
        peer.total_tx_bytes = int(peer.total_tx_bytes or 0) + delta_tx

    peer.rx_bytes = rx
    peer.tx_bytes = tx
    peer.rx_bps = rx_bps
    peer.tx_bps = tx_bps
    peer.last_seen_at = now
    if age is not None:
        peer.last_handshake_age_s = int(age)
        peer.last_handshake_at = now - timedelta(seconds=age)
    else:
        peer.last_handshake_age_s = None
        peer.last_handshake_at = None

    recent_handshake = age is not None and age <= threshold_s
    peer.online = bool((not disabled) and (recent_handshake or delta_rx > 0 or delta_tx > 0))

    db.add(
        PeerSample(
            peer_id=peer.id,
            ts=now,
            rx_bps=rx_bps,
            tx_bps=tx_bps,
            online=peer.online,
            handshake_age_s=peer.last_handshake_age_s,
        )
    )


def mark_peer_missing(peer: Peer, now) -> None:
    peer.observed_state = "missing"
    peer.online = False
    peer.rx_bps = 0.0
    peer.tx_bps = 0.0


def _add_sample_offline(db: Session, peer: Peer, now) -> None:
    db.add(
        PeerSample(
            peer_id=peer.id,
            ts=now,
            rx_bps=0.0,
            tx_bps=0.0,
            online=False,
            handshake_age_s=peer.last_handshake_age_s,
        )
    )


def _conflicting_managed_ids(records: list[dict[str, str]], db_peers: list[Peer]) -> dict[str, str]:
    """Detect managed peers whose tag/key on the router is inconsistent."""
    tag_map: dict[str, list[dict[str, str]]] = defaultdict(list)
    for rec in records:
        tag, _ = parse_tag(rec.get("comment"))
        if tag:
            tag_map[tag].append(rec)
    conflicts: dict[str, str] = {}
    for peer in db_peers:
        if peer.source != "managed" or peer.desired_state == "revoked":
            continue
        recs = tag_map.get(peer.id, [])
        if len(recs) > 1:
            conflicts[peer.id] = "дублируется тег wgctl в комментариях"
        elif len(recs) == 1:
            rec = recs[0]
            if (rec.get("interface") or "").strip() != peer.interface:
                conflicts[peer.id] = "пир с тегом найден на другом интерфейсе"
            elif rec.get("public-key") != peer.public_key:
                conflicts[peer.id] = "публичный ключ пира с тегом изменён на роутере"
    return conflicts


def sync_router_peers(
    db: Session,
    router: Router,
    client: routeros.RouterOSClient,
    remote_records: list[dict[str, str]],
    cache: dict[str, Any],
    now=None,
) -> dict[str, Any]:
    if now is None:
        now = utcnow()
    summary = _empty_summary()
    observed_ifaces = inventory.observed_peer_interfaces(router)
    existing_iface_names = {i["name"] for i in cache.get("interfaces", [])}

    def apply_filter(records: list[dict[str, str]]) -> list[dict[str, str]]:
        return [r for r in records if (r.get("interface") or "").strip() in observed_ifaces]

    all_remote = list(remote_records)
    remote = apply_filter(all_remote)
    db_peers = list(db.scalars(select(Peer).where(Peer.router_id == router.id)))
    mutated = False

    def reload_remote() -> None:
        nonlocal all_remote, remote
        all_remote = list(routeros.list_peer_records(client))
        remote = apply_filter(all_remote)

    # 1. Revoked peers must be removed from the router and free their address.
    #    Uses ALL remote records so queued revocations still apply if the interface
    #    was later excluded from monitoring.
    for peer in db_peers:
        if peer.desired_state != "revoked":
            continue
        rec = match_remote_peer(all_remote, peer)
        if rec is not None:
            try:
                routeros.remove_peer(client, rec[".id"])
                summary["removed"] += 1
                mutated = True
            except routeros.RouterOSError as exc:
                # Revocation failed: keep the peer pending, do NOT free its address.
                summary["errors"].append(f"Не удалось удалить отозванный пир: {exc}")
                continue
        peer.observed_state = "revoked"
        if peer.revoked_at is None:
            peer.revoked_at = now
        peer.online = False
        peer.rx_bps = 0.0
        peer.tx_bps = 0.0
        peer.state_explicit = False
        pool.release_allocation(db, router.id, peer.id)

    if mutated:
        reload_remote()
        mutated = False

    conflicts = _conflicting_managed_ids(all_remote, db_peers)
    conflict_ids = set(conflicts)
    for peer_id, reason in conflicts.items():
        summary["errors"].append(f"Конфликт пира: {reason}")

    # 2. Reconcile peers.
    for peer in db_peers:
        if peer.desired_state == "revoked":
            continue
        if peer.id in conflict_ids:
            peer.observed_state = "conflict"
            peer.online = False
            peer.rx_bps = 0.0
            peer.tx_bps = 0.0
            _add_sample_offline(db, peer, now)
            continue

        managed = peer.source == "managed"
        want_disabled = peer.desired_state == "disabled"

        if peer.interface not in observed_ifaces:
            # Interface no longer observed: never recreate/add peers here, but explicit
            # queued state changes for existing router records must still be applied.
            rec_all = match_remote_peer(all_remote, peer)
            if rec_all is not None:
                currently_disabled = parse_bool(rec_all.get("disabled"))
                target: bool | None = None
                if want_disabled and not currently_disabled:
                    target = True
                elif peer.state_explicit and peer.desired_state == "active" and currently_disabled:
                    target = False
                if target is not None:
                    try:
                        routeros.set_peer(client, rec_all[".id"], disabled=target)
                        summary["updated"] += 1
                        mutated = True
                        if not managed:
                            peer.state_explicit = False
                    except routeros.RouterOSError as exc:
                        summary["errors"].append(f"Не удалось обновить пир: {exc}")
            continue

        rec = match_remote_peer(remote, peer)
        if managed:
            if not peer.name:
                # Legacy managed peers created before the Name field existed:
                # adopt the name already set on the router instead of overwriting it.
                remote_name = (rec.get("name") or "").strip() if rec is not None else ""
                peer.name = remote_name or generate_peer_name(db, router.id)
            if not peer.comment:
                peer.comment = default_comment(peer.name)
            peer.state_explicit = True
        elif not peer.state_explicit:
            # Imported peers follow the router state unless an explicit operation was queued.
            continue

        if rec is None:
            if managed and peer.interface in existing_iface_names and peer.allowed_address:
                keepalive = (
                    peer.client_keepalive_s
                    if peer.client_keepalive_s is not None
                    else router.peer_keepalive_s
                )
                try:
                    routeros.add_peer(
                        client,
                        interface=peer.interface,
                        public_key=peer.public_key,
                        allowed_address=peer.allowed_address_raw or f"{peer.allowed_address}/32",
                        name=peer.name,
                        comment=format_comment(peer),
                        keepalive_s=keepalive,
                        preshared_key=decrypt_secret(peer.preshared_key_enc),
                        disabled=want_disabled,
                    )
                    summary["recreated"] += 1
                    mutated = True
                    pool.reserve_address_for_peer(db, router, peer.allowed_address, peer)
                except routeros.RouterOSError as exc:
                    summary["errors"].append(f"Не удалось пересоздать пир {peer.allowed_address}: {exc}")
            elif not managed:
                summary["errors"].append(
                    f"Импортированный пир {peer.allowed_address or peer.public_key[:8]} не найден на роутере"
                )
        else:
            changes: dict[str, Any] = {}
            currently_disabled = parse_bool(rec.get("disabled"))
            if currently_disabled != want_disabled:
                changes["disabled"] = want_disabled
            if managed:
                target_allowed = peer.allowed_address_raw or (
                    f"{peer.allowed_address}/32" if peer.allowed_address else None
                )
                if target_allowed and (rec.get("allowed-address") or "").strip() != target_allowed:
                    changes["allowed_address"] = target_allowed
                if peer.name and (rec.get("name") or "").strip() != peer.name:
                    changes["name"] = peer.name
            if changes:
                try:
                    routeros.set_peer(client, rec[".id"], **changes)
                    summary["updated"] += 1
                    mutated = True
                    if not managed:
                        peer.state_explicit = False
                except routeros.RouterOSError as exc:
                    summary["errors"].append(f"Не удалось обновить пир: {exc}")
            elif not managed:
                peer.state_explicit = False

    if mutated:
        reload_remote()
        mutated = False
        conflicts = _conflicting_managed_ids(all_remote, db_peers)
        conflict_ids = set(conflicts)

    # 3. Import existing peers and record telemetry for everything observed.
    existing_by_key = {(p.interface, p.public_key): p for p in db_peers}
    managed_by_id = {p.id: p for p in db_peers if p.source == "managed"}
    matched_ids: set[str] = set()

    for rec in remote:
        iface = (rec.get("interface") or "").strip()
        pub = rec.get("public-key") or ""
        tag, _clean_comment = parse_tag(rec.get("comment"))

        # A record carrying the tag of a known managed peer belongs to that peer
        # (even if its key conflicts) and must not be imported as a separate peer.
        if tag and tag in managed_by_id:
            managed_peer = managed_by_id[tag]
            if (
                managed_peer.id not in conflict_ids
                and managed_peer.desired_state != "revoked"
                and managed_peer.interface == iface
            ):
                apply_remote_observation(db, managed_peer, rec, now, router.online_threshold_s)
                matched_ids.add(managed_peer.id)
            continue

        peer: Peer | None = existing_by_key.get((iface, pub))

        if peer is None:
            hosts, raw, primary_v4 = parse_routeros_addresses(rec.get("allowed-address"))
            disabled = parse_bool(rec.get("disabled"))
            peer = Peer(
                id=new_id(),
                router_id=router.id,
                interface=iface,
                name=(rec.get("name") or "").strip() or None,
                public_key=pub,
                preshared_key_enc=None,
                comment=rec.get("comment") or None,
                tag=None,
                allowed_address=primary_v4,
                allowed_address_raw=raw,
                owner=None,
                source="imported",
                desired_state="disabled" if disabled else "active",
                observed_state="disabled" if disabled else "active",
                state_explicit=False,
                last_seen_at=None,
            )
            db.add(peer)
            db.flush()
            existing_by_key[(iface, pub)] = peer
            summary["imported"] += 1
            for host in hosts:
                if ":" not in host:
                    _alloc, conflict = pool.reserve_address_for_peer(db, router, host, peer)
                    if conflict:
                        summary["errors"].append(f"Конфликт адреса {host}: уже закреплён за другим пиром")
        elif peer.source == "imported":
            if "name" in rec:
                peer.name = (rec.get("name") or "").strip() or None
            if "comment" in rec:
                peer.comment = rec.get("comment") or None
            old_hosts, _old_raw, _old_primary = parse_routeros_addresses(peer.allowed_address_raw)
            hosts, raw, primary_v4 = parse_routeros_addresses(rec.get("allowed-address"))
            new_v4 = {h for h in hosts if ":" not in h}
            for old_host in old_hosts:
                if ":" not in old_host and old_host not in new_v4:
                    pool.release_address_for_peer(db, router.id, peer.id, old_host)
            peer.allowed_address_raw = raw
            peer.allowed_address = primary_v4
            for host in new_v4:
                _alloc, conflict = pool.reserve_address_for_peer(db, router, host, peer)
                if conflict:
                    summary["errors"].append(f"Конфликт адреса {host}: уже закреплён за другим пиром")

        apply_remote_observation(db, peer, rec, now, router.online_threshold_s)
        if peer.source == "imported" and not peer.state_explicit and peer.desired_state != "revoked":
            peer.desired_state = "disabled" if parse_bool(rec.get("disabled")) else "active"
        matched_ids.add(peer.id)

    # 4. Peers that disappeared from the router.
    for peer in db_peers:
        if peer.desired_state == "revoked":
            continue
        if peer.observed_state == "conflict":
            continue
        if peer.interface not in observed_ifaces:
            continue
        if peer.id in matched_ids:
            continue
        if peer.source == "managed" and peer.id in conflict_ids:
            continue
        mark_peer_missing(peer, now)
        if peer.source == "imported":
            # The peer was removed directly on the router; free its address so the pool
            # can hand it out again while keeping the record for history/audit.
            pool.release_allocation(db, router.id, peer.id)
        _add_sample_offline(db, peer, now)

    db.flush()
    return summary


def poll_router(db: Session, router: Router) -> dict[str, Any]:
    """One poll + import + reconcile cycle for a router. Caller owns error handling."""
    summary = _empty_summary()
    with router_lock(db, router.id):
        db.refresh(router)
        client: routeros.RouterOSClient | None = None
        try:
            client = routeros.build_client(router)
            client.connect()
            cache = inventory.refresh_inventory(db, router, client)
            issues = inventory.validate_configured(router, cache)
            records = routeros.list_peer_records(client)
            now = utcnow()
            summary = sync_router_peers(db, router, client, records, cache, now)
            router.last_sync_at = now
            all_errors = list(issues) + list(summary.get("errors") or [])
            if all_errors:
                router.status = "error"
                router.last_error = "; ".join(all_errors)[:500]
            else:
                router.status = "ok"
                router.last_error = None
            db.commit()
            return summary
        except routeros.RouterOSError as exc:
            db.rollback()
            fresh = db.get(Router, router.id)
            if fresh is not None:
                fresh.status = "error"
                fresh.last_error = str(exc)[:500]
                fresh.last_sync_at = utcnow()
                # Telemetry is stale while the router is unreachable.
                for peer in db.scalars(select(Peer).where(Peer.router_id == router.id)):
                    peer.online = False
                    peer.rx_bps = 0.0
                    peer.tx_bps = 0.0
                db.commit()
            raise
        finally:
            if client is not None:
                client.close()


def safe_poll_router(db: Session, router: Router) -> dict[str, Any] | None:
    """Poll router swallowing errors after persisting router error status."""
    try:
        return poll_router(db, router)
    except routeros.RouterOSError:
        return None


def cleanup_pending_credentials(db: Session, now=None) -> int:
    from sqlalchemy import delete

    from app.models.entities import PendingCredential

    if now is None:
        now = utcnow()
    result = db.execute(
        delete(PendingCredential).where(PendingCredential.expires_at < now),
        execution_options={"synchronize_session": False},
    )
    return result.rowcount or 0
