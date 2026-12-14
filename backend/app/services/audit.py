from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import AuditLog


def log_audit(
    db: Session,
    *,
    actor: str,
    action: str,
    router_id: str | None = None,
    peer_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            actor=actor or "system",
            action=action,
            router_id=router_id,
            peer_id=peer_id,
            details=details or {},
        )
    )
