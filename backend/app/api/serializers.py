from __future__ import annotations

from typing import Any

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session

from app.core.timeutil import iso
from app.models.entities import AuditLog, Peer, Router


def peer_status(peer: Peer) -> str:
    if peer.desired_state == "revoked" or peer.observed_state == "revoked":
        return "revoked"
    if peer.observed_state == "conflict":
        return "conflict"
    if peer.observed_state == "missing":
        return "missing"
    if peer.desired_state == "disabled" or peer.observed_state == "disabled":
        return "disabled"
    if peer.desired_state != "active":
        return "pending"
    return "online" if peer.online else "offline"


def serialize_peer(peer: Peer) -> dict[str, Any]:
    return {
        "id": peer.id,
        "router_id": peer.router_id,
        "interface": peer.interface,
        "name": peer.name,
        "public_key": peer.public_key,
        "comment": peer.comment,
        "owner": peer.owner,
        "allowed_address": peer.allowed_address,
        "allowed_address_raw": peer.allowed_address_raw,
        "source": peer.source,
        "desired_state": peer.desired_state,
        "observed_state": peer.observed_state,
        "status": peer_status(peer),
        "online": bool(peer.online),
        "last_handshake_at": iso(peer.last_handshake_at),
        "last_handshake_age_s": peer.last_handshake_age_s,
        "rx_bytes": int(peer.rx_bytes or 0),
        "tx_bytes": int(peer.tx_bytes or 0),
        "rx_bps": round(float(peer.rx_bps or 0), 2),
        "tx_bps": round(float(peer.tx_bps or 0), 2),
        "total_rx_bytes": int(peer.total_rx_bytes or 0),
        "total_tx_bytes": int(peer.total_tx_bytes or 0),
        "last_seen_at": iso(peer.last_seen_at),
        "created_at": iso(peer.created_at),
        "updated_at": iso(peer.updated_at),
        "revoked_at": iso(peer.revoked_at),
    }


def serialize_router(db: Session, router: Router) -> dict[str, Any]:
    import_names = [ri.name for ri in router.interfaces if ri.import_enabled]
    counts = db.execute(
        select(
            func.count(Peer.id),
            func.coalesce(func.sum(cast(Peer.online, Integer)), 0),
        ).where(Peer.router_id == router.id, Peer.desired_state != "revoked")
    ).one()
    try:
        total, online = int(counts[0] or 0), int(counts[1] or 0)
    except Exception:
        total, online = 0, 0
    return {
        "id": router.id,
        "name": router.name,
        "host": router.host,
        "api_port": router.api_port,
        "use_tls": router.use_tls,
        "tls_verify": bool(getattr(router, "tls_verify", True)),
        "transport": router.transport,
        "username": router.username,
        "has_password": bool(router.password_enc),
        "enabled": router.enabled,
        "poll_interval_s": router.poll_interval_s,
        "import_interfaces": import_names,
        "create_interface": router.create_interface,
        "pool_name": router.pool_name,
        "peer_dns": list(router.peer_dns or []),
        "public_endpoint": router.public_endpoint,
        "peer_allowed_ips": list(router.peer_allowed_ips or []),
        "peer_keepalive_s": router.peer_keepalive_s,
        "psk_enabled": router.psk_enabled,
        "online_threshold_s": router.online_threshold_s,
        "status": router.status,
        "last_sync_at": iso(router.last_sync_at),
        "last_error": router.last_error,
        "router_version": router.router_version,
        "identity": router.identity,
        "peers_total": total,
        "peers_online": online,
        "created_at": iso(router.created_at),
        "updated_at": iso(router.updated_at),
    }


def serialize_audit(entry: AuditLog) -> dict[str, Any]:
    return {
        "id": entry.id,
        "ts": iso(entry.ts),
        "actor": entry.actor,
        "action": entry.action,
        "router_id": entry.router_id,
        "peer_id": entry.peer_id,
        "details": entry.details or {},
    }
