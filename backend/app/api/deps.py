from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app.models.entities import Peer, Router


def require_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise HTTPException(status_code=401, detail="Не авторизован")
    return str(user)


def get_router_or_404(db: Session, router_id: str) -> Router:
    router = db.get(Router, router_id)
    if router is None:
        raise HTTPException(status_code=404, detail="Роутер не найден")
    return router


def get_peer_or_404(db: Session, peer_id: str) -> Peer:
    peer = db.get(Peer, peer_id)
    if peer is None:
        raise HTTPException(status_code=404, detail="Пир не найден")
    return peer
