from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import require_user
from app.services import iplist

router = APIRouter(prefix="/api/allowed-ips", tags=["allowed-ips"])


@router.get("/presets")
def allowed_ips_presets(user: str = Depends(require_user)):
    return {"presets": iplist.list_presets()}


@router.get("/presets/{preset_id}")
def allowed_ips_preset(preset_id: str, user: str = Depends(require_user)):
    try:
        return iplist.get_preset(preset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Пресет не найден") from exc
    except iplist.IplistError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
