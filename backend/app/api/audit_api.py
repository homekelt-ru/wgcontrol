from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_user
from app.api.serializers import serialize_audit
from app.core.db import get_db
from app.models.entities import AuditLog

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("")
def list_audit(
    router_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: str = Depends(require_user),
):
    stmt = select(AuditLog)
    if router_id:
        stmt = stmt.where(AuditLog.router_id == router_id)
    entries = list(db.scalars(stmt.order_by(AuditLog.id.desc()).limit(limit)))
    return [serialize_audit(e) for e in entries]
