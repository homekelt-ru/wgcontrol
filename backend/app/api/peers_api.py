from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_peer_or_404, get_router_or_404, require_user
from app.api.serializers import peer_status, serialize_peer
from app.core.db import get_db
from app.models.entities import Peer, Router
from app.schemas.payloads import PeerCreateIn, StatsClearIn
from app.services import audit, peers as peers_service, stats
from app.services.peers import PeerCreateParams, PeerOperationError

router = APIRouter(prefix="/api", tags=["peers"])


def _raise(exc: PeerOperationError):
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/routers/{router_id}/peers")
def list_peers(
    router_id: str,
    q: str | None = None,
    source: str | None = None,
    interface: str | None = None,
    status: str | None = None,
    include_revoked: bool = False,
    db: Session = Depends(get_db),
    user: str = Depends(require_user),
):
    router = get_router_or_404(db, router_id)
    stmt = select(Peer).where(Peer.router_id == router.id)
    if not include_revoked:
        stmt = stmt.where(Peer.desired_state != "revoked")
    rows = list(db.scalars(stmt.order_by(Peer.created_at.desc())))
    out = [serialize_peer(p) for p in rows]
    if source:
        out = [p for p in out if p["source"] == source]
    if interface:
        out = [p for p in out if p["interface"] == interface]
    if status:
        out = [p for p in out if p["status"] == status]
    if q:
        needle = q.strip().lower()
        out = [
            p
            for p in out
            if needle in (p["name"] or "").lower()
            or needle in (p["comment"] or "").lower()
            or needle in (p["owner"] or "").lower()
            or needle in (p["allowed_address"] or "").lower()
            or needle in p["public_key"].lower()
        ]
    return out


@router.post("/routers/{router_id}/peers", status_code=201)
def create_peer(
    router_id: str,
    payload: PeerCreateIn,
    db: Session = Depends(get_db),
    user: str = Depends(require_user),
):
    router_obj = get_router_or_404(db, router_id)
    params = PeerCreateParams(
        name=payload.name,
        comment=payload.comment,
        owner=payload.owner,
        psk=payload.psk,
        dns=payload.dns,
        allowed_ips=payload.allowed_ips,
        keepalive_s=payload.keepalive_s,
    )
    try:
        result = peers_service.create_peer(db, router_obj, params, actor=user)
    except PeerOperationError as exc:
        _raise(exc)
    return {
        "peer": serialize_peer(result["peer"]),
        "config": result["config"],
        "qr": result["qr"],
    }


@router.get("/routers/{router_id}/peers/sparklines")
def sparklines(
    router_id: str,
    range: str = Query(default="1h"),
    db: Session = Depends(get_db),
    user: str = Depends(require_user),
):
    router_obj = get_router_or_404(db, router_id)
    try:
        return stats.router_sparklines(db, router_obj.id, range)
    except stats.StatsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/routers/{router_id}/stats/overview")
def overview(
    router_id: str,
    range: str = Query(default="24h"),
    db: Session = Depends(get_db),
    user: str = Depends(require_user),
):
    router_obj = get_router_or_404(db, router_id)
    try:
        return stats.router_overview(db, router_obj.id, range)
    except stats.StatsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/peers/{peer_id}")
def get_peer(peer_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    peer = get_peer_or_404(db, peer_id)
    router_obj = db.get(Router, peer.router_id)
    return {"peer": serialize_peer(peer), "router_name": router_obj.name if router_obj else None}


def _load_peer_with_router(db: Session, peer_id: str) -> tuple[Peer, Router]:
    peer = get_peer_or_404(db, peer_id)
    router_obj = get_router_or_404(db, peer.router_id)
    return peer, router_obj


@router.post("/peers/{peer_id}/disable")
def disable_peer(peer_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    peer, router_obj = _load_peer_with_router(db, peer_id)
    try:
        peer, warning = peers_service.set_peer_desired_state(db, router_obj, peer, "disabled", actor=user)
    except PeerOperationError as exc:
        _raise(exc)
    return {"peer": serialize_peer(peer), "warning": warning}


@router.post("/peers/{peer_id}/enable")
def enable_peer(peer_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    peer, router_obj = _load_peer_with_router(db, peer_id)
    try:
        peer, warning = peers_service.set_peer_desired_state(db, router_obj, peer, "active", actor=user)
    except PeerOperationError as exc:
        _raise(exc)
    return {"peer": serialize_peer(peer), "warning": warning}


@router.post("/peers/{peer_id}/revoke")
def revoke_peer(peer_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    peer, router_obj = _load_peer_with_router(db, peer_id)
    try:
        peer, warning = peers_service.set_peer_desired_state(db, router_obj, peer, "revoked", actor=user)
    except PeerOperationError as exc:
        _raise(exc)
    return {"peer": serialize_peer(peer), "warning": warning}


@router.post("/peers/{peer_id}/rotate")
def rotate_peer(peer_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    peer, router_obj = _load_peer_with_router(db, peer_id)
    try:
        result = peers_service.rotate_peer_keys(db, router_obj, peer, actor=user)
    except PeerOperationError as exc:
        _raise(exc)
    return {
        "peer": serialize_peer(result["peer"]),
        "config": result["config"],
        "qr": result["qr"],
    }


@router.delete("/peers/{peer_id}")
def delete_peer(peer_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    peer, router_obj = _load_peer_with_router(db, peer_id)
    try:
        peers_service.delete_peer_record(db, router_obj, peer, actor=user)
    except PeerOperationError as exc:
        _raise(exc)
    return {"ok": True}


@router.get("/peers/{peer_id}/stats")
def peer_stats(
    peer_id: str,
    range: str = Query(default="1h"),
    db: Session = Depends(get_db),
    user: str = Depends(require_user),
):
    peer = get_peer_or_404(db, peer_id)
    try:
        data = stats.peer_series(db, peer, range)
    except stats.StatsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    data["total_rx_bytes"] = int(peer.total_rx_bytes or 0)
    data["total_tx_bytes"] = int(peer.total_tx_bytes or 0)
    return data


@router.post("/peers/{peer_id}/stats/clear")
def clear_peer_stats(
    peer_id: str,
    payload: StatsClearIn | None = None,
    db: Session = Depends(get_db),
    user: str = Depends(require_user),
):
    peer = get_peer_or_404(db, peer_id)
    reset_totals = payload.reset_totals if payload is not None else True
    stats.clear_stats(db, peer_ids=[peer.id], reset_totals=reset_totals)
    audit.log_audit(
        db,
        actor=user,
        action="stats.clear_peer",
        router_id=peer.router_id,
        peer_id=peer.id,
        details={"reset_totals": reset_totals},
    )
    db.commit()
    return {"ok": True}


@router.post("/stats/clear")
def clear_all_stats(
    payload: StatsClearIn | None = None,
    db: Session = Depends(get_db),
    user: str = Depends(require_user),
):
    reset_totals = payload.reset_totals if payload is not None else True
    affected = stats.clear_stats(db, reset_totals=reset_totals)
    audit.log_audit(db, actor=user, action="stats.clear_all", details={"peers": affected, "reset_totals": reset_totals})
    db.commit()
    return {"ok": True, "affected_peers": affected}
