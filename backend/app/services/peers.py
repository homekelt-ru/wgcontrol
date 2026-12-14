from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.crypto import decrypt_secret, encrypt_secret, generate_keypair, generate_psk
from app.core.timeutil import utcnow
from app.models.entities import (
    Peer,
    PeerAllocation,
    PeerSample,
    PeerSample1m,
    PendingCredential,
    Router,
    new_id,
)
from app.services import audit, config_gen, inventory, pool, routeros
from app.services.locks import router_lock


class PeerOperationError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class PeerCreateParams:
    name: str | None = None
    comment: str | None = None
    owner: str | None = None
    psk: bool | None = None
    dns: list[str] | None = None
    allowed_ips: list[str] | None = None
    keepalive_s: int | None = None


def generate_peer_name(db: Session, router_id: str) -> str:
    """Generate the next free ``peerN`` name for a router."""
    existing = {
        (name or "").strip().lower()
        for name in db.scalars(select(Peer.name).where(Peer.router_id == router_id))
        if name
    }
    n = 1
    while f"peer{n}" in existing:
        n += 1
    return f"peer{n}"


def default_comment(peer_name: str) -> str:
    return f"auto:{peer_name}"


def _unique_peer_name(db: Session, router_id: str, requested: str | None) -> str:
    if requested and requested.strip():
        candidate = requested.strip()
        existing = {
            (name or "").strip().lower()
            for name in db.scalars(select(Peer.name).where(Peer.router_id == router_id))
            if name
        }
        if candidate.lower() in existing:
            raise PeerOperationError(f"Имя пира «{candidate}» уже используется на этом роутере", 409)
        return candidate
    return generate_peer_name(db, router_id)


_TAG_RE = re.compile(r"^wgctl:([0-9a-fA-F-]{36})(?:\s+(.*))?$", re.DOTALL)


def parse_tag(comment: str | None) -> tuple[str | None, str | None]:
    if not comment:
        return None, None
    m = _TAG_RE.match(comment.strip())
    if not m:
        return None, comment
    return m.group(1), (m.group(2) or None)


def format_comment(peer: Peer) -> str:
    base = f"wgctl:{peer.id}"
    if peer.tag is None:
        peer.tag = base
    if peer.comment:
        return f"{base} {peer.comment}".strip()
    return base


def _mark_router_error(router: Router | None, exc: Exception) -> None:
    if router is None:
        return
    router.status = "error"
    router.last_error = str(exc)[:500]


def match_remote_peer(records: list[dict[str, str]], peer: Peer) -> dict[str, str] | None:
    for rec in records:
        if (rec.get("interface") or "").strip() != peer.interface:
            continue
        tag, _ = parse_tag(rec.get("comment"))
        if tag and tag == peer.id:
            return rec
    for rec in records:
        if (rec.get("interface") or "").strip() != peer.interface:
            continue
        if rec.get("public-key") == peer.public_key:
            return rec
    return None


def _client_params_for(router: Router, params: PeerCreateParams) -> tuple[list[str], list[str], int]:
    keepalive = params.keepalive_s if params.keepalive_s is not None else router.peer_keepalive_s
    dns = params.dns if params.dns is not None else list(router.peer_dns or [])
    allowed_ips = params.allowed_ips if params.allowed_ips is not None else list(router.peer_allowed_ips or [])
    return list(dns), list(allowed_ips), keepalive


def _config_for_peer(
    *,
    private_key: str,
    ip: str,
    iface: dict,
    router: Router,
    psk: str | None,
    dns: list[str],
    allowed_ips: list[str],
    keepalive: int,
) -> tuple[str, str]:
    config = config_gen.build_client_config(
        private_key=private_key,
        address=ip,
        dns=dns,
        mtu=int(iface.get("mtu") or 1420),
        peer_public_key=iface.get("public_key", ""),
        preshared_key=psk,
        endpoint=router.public_endpoint or "",
        allowed_ips=allowed_ips,
        keepalive_s=keepalive,
    )
    return config, config_gen.render_qr_data_url(config)


def create_peer(db: Session, router: Router, params: PeerCreateParams, actor: str) -> dict:
    if not router.enabled:
        raise PeerOperationError("Роутер отключён", 400)
    if not router.create_interface:
        raise PeerOperationError("Для роутера не задан интерфейс создания пиров", 400)
    if not router.pool_name:
        raise PeerOperationError("Для роутера не задан пул адресов", 400)
    if not router.public_endpoint:
        raise PeerOperationError("Не задан публичный endpoint (public_endpoint) для клиентских конфигов", 400)

    with router_lock(db, router.id):
        db.refresh(router)
        client: routeros.RouterOSClient | None = None
        try:
            client = routeros.build_client(router)
            try:
                client.connect()
            except routeros.RouterOSError as exc:
                _mark_router_error(router, exc)
                db.commit()
                raise PeerOperationError(f"Роутер недоступен: {exc}", 502) from exc

            cache = inventory.refresh_inventory(db, router, client)
            issues = inventory.validate_configured(router, cache)
            if issues:
                router.status = "error"
                router.last_error = "; ".join(issues)
                db.commit()
                raise PeerOperationError("; ".join(issues), 400)
            iface = inventory.find_interface(cache, router.create_interface)
            live_pool = inventory.find_pool(cache, router.pool_name)
            if iface is None or live_pool is None:
                raise PeerOperationError("Интерфейс создания или пул не найдены на роутере", 400)
            pool.refresh_pool_cache(db, router, live_pool)

            # Reserve addresses of every peer currently present on the router so a peer
            # created before the first full sync cannot steal an existing address.
            live_records = routeros.list_peer_records(client)
            pool.reserve_live_records(db, router, live_records)

            private_key, public_key = generate_keypair()
            use_psk = router.psk_enabled if params.psk is None else params.psk
            psk = generate_psk() if use_psk else None
            peer_name = _unique_peer_name(db, router.id, params.name)
            peer_comment = (params.comment or "").strip() or default_comment(peer_name)
            dns, allowed_ips, keepalive = _client_params_for(router, params)

            peer = Peer(
                id=new_id(),
                router_id=router.id,
                interface=router.create_interface,
                name=peer_name,
                public_key=public_key,
                preshared_key_enc=encrypt_secret(psk),
                comment=peer_comment,
                owner=(params.owner or "").strip() or None,
                source="managed",
                desired_state="active",
                observed_state="active",
                state_explicit=True,
                client_dns=dns,
                client_allowed_ips=allowed_ips,
                client_keepalive_s=keepalive,
                last_seen_at=None,
            )
            peer.tag = f"wgctl:{peer.id}"
            db.add(peer)
            db.flush()

            try:
                ip, allocation = pool.allocate_address(db, router)
            except pool.PoolError as exc:
                raise PeerOperationError(str(exc), 400) from exc
            peer.allowed_address = ip
            peer.allowed_address_raw = f"{ip}/32"
            allocation.peer_id = peer.id
            allocation.state = "reserved"

            pending = PendingCredential(
                peer_id=peer.id,
                private_key_enc=encrypt_secret(private_key) or "",
                expires_at=utcnow() + timedelta(minutes=15),
            )
            db.add(pending)
            db.flush()

            # Build config/QR before touching the router: a local error must not leave
            # an unmanaged peer behind on RouterOS.
            try:
                config, qr = _config_for_peer(
                    private_key=private_key,
                    ip=ip,
                    iface=iface,
                    router=router,
                    psk=psk,
                    dns=dns,
                    allowed_ips=allowed_ips,
                    keepalive=keepalive,
                )
            except ValueError as exc:
                raise PeerOperationError(str(exc), 400) from exc

            # Persist intent (peer + pending credential) in its own transaction. The
            # encrypted private key survives a crash until TTL and reconcile can restore
            # a missing router peer from the stored public key.
            db.commit()

            add_error: routeros.RouterOSError | None = None
            try:
                routeros.add_peer(
                    client,
                    interface=peer.interface,
                    public_key=public_key,
                    allowed_address=peer.allowed_address_raw,
                    name=peer.name,
                    comment=format_comment(peer),
                    keepalive_s=keepalive,
                    preshared_key=psk,
                )
            except routeros.RouterOSError as exc:
                add_error = exc

            if add_error is not None:
                # A timeout may happen after the router actually applied the command.
                # Verify through a fresh connection (the original one may be closed).
                found = False
                lookup: routeros.RouterOSClient | None = None
                try:
                    lookup = routeros.build_client(router)
                    lookup.connect()
                    for rec in routeros.list_peer_records(lookup):
                        if (rec.get("interface") or "").strip() == peer.interface and (
                            rec.get("public-key") == public_key
                            or parse_tag(rec.get("comment"))[0] == peer.id
                        ):
                            found = True
                            break
                except routeros.RouterOSError:
                    found = False
                finally:
                    if lookup is not None:
                        lookup.close()

                if not found:
                    peer_db = db.get(Peer, peer.id)
                    if peer_db is not None:
                        db.delete(peer_db)
                    for alloc in db.scalars(select(PeerAllocation).where(PeerAllocation.peer_id == peer.id)):
                        db.delete(alloc)
                    for cred in db.scalars(select(PendingCredential).where(PendingCredential.peer_id == peer.id)):
                        db.delete(cred)
                    _mark_router_error(db.get(Router, router.id), add_error)
                    audit.log_audit(
                        db,
                        actor=actor,
                        action="peer.create_failed",
                        router_id=router.id,
                        peer_id=peer.id,
                        details={"error": str(add_error)[:300]},
                    )
                    db.commit()
                    raise PeerOperationError(f"Не удалось добавить пир на роутер: {add_error}", 502) from add_error

            peer_db = db.get(Peer, peer.id)
            allocation_db = db.scalar(select(PeerAllocation).where(PeerAllocation.peer_id == peer.id))
            if allocation_db is not None:
                allocation_db.state = "assigned"
            for cred in db.scalars(select(PendingCredential).where(PendingCredential.peer_id == peer.id)):
                db.delete(cred)
            router_db = db.get(Router, router.id)
            if router_db is not None:
                router_db.status = "ok"
                router_db.last_error = None
            audit.log_audit(
                db,
                actor=actor,
                action="peer.create",
                router_id=router.id,
                peer_id=peer.id,
                details={"interface": peer.interface, "address": ip, "name": peer.name, "psk": bool(psk)},
            )
            db.commit()
            if peer_db is not None:
                db.refresh(peer_db)
            return {"peer": peer_db, "config": config, "qr": qr}
        except PeerOperationError:
            raise
        except routeros.RouterOSError as exc:
            db.rollback()
            fresh = db.get(Router, router.id)
            _mark_router_error(fresh, exc)
            db.commit()
            raise PeerOperationError(f"Ошибка RouterOS: {exc}", 502) from exc
        finally:
            if client is not None:
                client.close()


def rotate_peer_keys(db: Session, router: Router, peer: Peer, actor: str) -> dict:
    if not router.public_endpoint:
        raise PeerOperationError("Не задан публичный endpoint для клиентских конфигов", 400)

    with router_lock(db, router.id):
        db.refresh(router)
        db.refresh(peer)
        if peer.desired_state == "revoked":
            raise PeerOperationError("Пир отозван; создайте новый пир", 409)
        if not peer.allowed_address:
            raise PeerOperationError("У пира нет выделенного адреса для ротации", 400)

        if peer.source == "imported":
            hosts, _raw, _primary = routeros.parse_routeros_addresses(peer.allowed_address_raw)
            if peer.allowed_address not in hosts:
                raise PeerOperationError(
                    "Нельзя автоматически сформировать клиентский конфиг: у пира в allowed-address "
                    "указана подсеть, а не отдельный адрес /32",
                    400,
                )

        client: routeros.RouterOSClient | None = None
        try:
            client = routeros.build_client(router)
            try:
                client.connect()
            except routeros.RouterOSError as exc:
                _mark_router_error(router, exc)
                db.commit()
                raise PeerOperationError(f"Роутер недоступен: {exc}", 502) from exc

            cache = inventory.refresh_inventory(db, router, client)
            iface = inventory.find_interface(cache, peer.interface)
            if iface is None:
                raise PeerOperationError(f"Интерфейс '{peer.interface}' не найден на роутере", 400)

            records = routeros.list_peer_records(client)
            rec = match_remote_peer(records, peer)
            if rec is None:
                raise PeerOperationError("Пир не найден на роутере; дождитесь синхронизации", 409)

            private_key, public_key = generate_keypair()
            old_psk = decrypt_secret(peer.preshared_key_enc)
            want_psk = router.psk_enabled or bool(old_psk)
            new_psk = generate_psk() if want_psk else None

            dns = list(peer.client_dns) if peer.client_dns is not None else list(router.peer_dns or [])
            allowed_ips = (
                list(peer.client_allowed_ips)
                if peer.client_allowed_ips is not None
                else list(router.peer_allowed_ips or [])
            )
            keepalive = (
                peer.client_keepalive_s
                if peer.client_keepalive_s is not None
                else router.peer_keepalive_s
            )
            # Prepare the new config before mutating the router.
            try:
                config, qr = _config_for_peer(
                    private_key=private_key,
                    ip=peer.allowed_address,
                    iface=iface,
                    router=router,
                    psk=new_psk,
                    dns=dns,
                    allowed_ips=allowed_ips,
                    keepalive=keepalive,
                )
            except ValueError as exc:
                raise PeerOperationError(str(exc), 400) from exc

            try:
                routeros.set_peer(
                    client,
                    rec[".id"],
                    public_key=public_key,
                    preshared_key=(new_psk if new_psk else ""),
                )
            except routeros.RouterOSError as exc:
                _mark_router_error(router, exc)
                db.commit()
                raise PeerOperationError(f"Не удалось обновить ключи на роутере: {exc}", 502) from exc

            peer.public_key = public_key
            peer.preshared_key_enc = encrypt_secret(new_psk)
            router.status = "ok"
            router.last_error = None
            audit.log_audit(
                db,
                actor=actor,
                action="peer.rotate",
                router_id=router.id,
                peer_id=peer.id,
                details={"address": peer.allowed_address},
            )
            db.commit()
            db.refresh(peer)
            return {"peer": peer, "config": config, "qr": qr}
        except PeerOperationError:
            raise
        except routeros.RouterOSError as exc:
            db.rollback()
            fresh = db.get(Router, router.id)
            _mark_router_error(fresh, exc)
            db.commit()
            raise PeerOperationError(f"Ошибка RouterOS: {exc}", 502) from exc
        finally:
            if client is not None:
                client.close()


def set_peer_desired_state(
    db: Session, router: Router, peer: Peer, state: str, actor: str
) -> tuple[Peer, str | None]:
    if state not in ("active", "disabled", "revoked"):
        raise PeerOperationError("Некорректное состояние", 400)

    warning: str | None = None
    with router_lock(db, router.id):
        db.refresh(router)
        db.refresh(peer)
        if peer.desired_state == "revoked" and state != "revoked":
            raise PeerOperationError("Отозванный пир нельзя включить; создайте новый или ротируйте ключи", 409)

        peer.desired_state = state
        peer.state_explicit = True
        client: routeros.RouterOSClient | None = None
        try:
            client = routeros.build_client(router)
            client.connect()
            records = routeros.list_peer_records(client)
            rec = match_remote_peer(records, peer)
            if state == "revoked":
                if rec is not None:
                    routeros.remove_peer(client, rec[".id"])
                peer.observed_state = "revoked"
                peer.revoked_at = utcnow()
                peer.online = False
                peer.rx_bps = 0.0
                peer.tx_bps = 0.0
                peer.state_explicit = False
                pool.release_allocation(db, router.id, peer.id)
            else:
                target_disabled = state == "disabled"
                if rec is not None:
                    currently_disabled = str(rec.get("disabled", "false")).lower() in ("true", "yes")
                    if currently_disabled != target_disabled:
                        routeros.set_peer(client, rec[".id"], disabled=target_disabled)
                    peer.observed_state = "disabled" if target_disabled else "active"
                    if peer.source == "imported":
                        peer.state_explicit = False
                else:
                    peer.observed_state = "missing"
                    warning = "Пир не найден на роутере; изменение применится при следующей синхронизации"
            audit.log_audit(
                db,
                actor=actor,
                action=f"peer.{state}",
                router_id=router.id,
                peer_id=peer.id,
                details={"queued": warning is not None},
            )
            db.commit()
        except routeros.RouterOSError as exc:
            warning = f"Роутер недоступен: {exc}. Изменение будет применено при следующей синхронизации."
            audit.log_audit(
                db,
                actor=actor,
                action=f"peer.{state}",
                router_id=router.id,
                peer_id=peer.id,
                details={"queued": True, "error": str(exc)[:300]},
            )
            db.commit()
        finally:
            if client is not None:
                client.close()
    db.refresh(peer)
    return peer, warning


def delete_peer_record(db: Session, router: Router, peer: Peer, actor: str) -> None:
    with router_lock(db, router.id):
        db.refresh(router)
        db.refresh(peer)
        client: routeros.RouterOSClient | None = None
        try:
            client = routeros.build_client(router)
            try:
                client.connect()
            except routeros.RouterOSError as exc:
                _mark_router_error(router, exc)
                db.commit()
                raise PeerOperationError(f"Роутер недоступен: {exc}", 502) from exc
            records = routeros.list_peer_records(client)
            rec = match_remote_peer(records, peer)
            if rec is not None:
                routeros.remove_peer(client, rec[".id"])
            peer_id = peer.id
            pool.release_allocation(db, router.id, peer_id)
            db.execute(
                delete(PendingCredential).where(PendingCredential.peer_id == peer_id),
                execution_options={"synchronize_session": False},
            )
            db.execute(
                delete(PeerSample).where(PeerSample.peer_id == peer_id),
                execution_options={"synchronize_session": False},
            )
            db.execute(
                delete(PeerSample1m).where(PeerSample1m.peer_id == peer_id),
                execution_options={"synchronize_session": False},
            )
            audit.log_audit(
                db,
                actor=actor,
                action="peer.delete",
                router_id=router.id,
                peer_id=peer_id,
                details={"interface": peer.interface, "address": peer.allowed_address},
            )
            db.delete(peer)
            db.commit()
        except PeerOperationError:
            raise
        except routeros.RouterOSError as exc:
            db.rollback()
            raise PeerOperationError(f"Ошибка RouterOS: {exc}", 502) from exc
        finally:
            if client is not None:
                client.close()
