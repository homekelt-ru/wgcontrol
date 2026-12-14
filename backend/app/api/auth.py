import secrets
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import require_user
from app.core.config import get_settings
from app.schemas.payloads import LoginIn

router = APIRouter(prefix="/api/auth", tags=["auth"])

_attempts: dict[tuple[str, str], list[float]] = {}
_attempts_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check_rate_limit(key: tuple[str, str]) -> None:
    settings = get_settings()
    now = time.monotonic()
    window = settings.login_window_s
    with _attempts_lock:
        stamps = [t for t in _attempts.get(key, []) if now - t < window]
        _attempts[key] = stamps
        if len(stamps) >= settings.login_max_attempts:
            raise HTTPException(
                status_code=429,
                detail="Слишком много неудачных попыток входа. Попробуйте позже.",
            )


def _record_failure(key: tuple[str, str]) -> None:
    with _attempts_lock:
        _attempts.setdefault(key, []).append(time.monotonic())


def _reset_failures(key: tuple[str, str]) -> None:
    with _attempts_lock:
        _attempts.pop(key, None)


@router.post("/login")
def login(payload: LoginIn, request: Request):
    settings = get_settings()
    key = (_client_ip(request), payload.username.strip().lower())
    _check_rate_limit(key)
    user_ok = secrets.compare_digest(payload.username.encode("utf-8"), settings.admin_username.encode("utf-8"))
    pass_ok = secrets.compare_digest(payload.password.encode("utf-8"), settings.admin_password.encode("utf-8"))
    if not (user_ok and pass_ok):
        _record_failure(key)
        raise HTTPException(status_code=401, detail="Неверный логин или пароль")
    _reset_failures(key)
    request.session["user"] = settings.admin_username
    return {"user": settings.admin_username}


@router.post("/logout")
def logout(request: Request, user: str = Depends(require_user)):
    request.session.clear()
    return {"ok": True}


@router.get("/me")
def me(user: str = Depends(require_user)):
    return {"user": user}
