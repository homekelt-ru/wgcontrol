from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from app.api import audit_api, auth, peers_api, presets_api, routers_api, tools_api
from app.core.config import get_settings
from app.core.db import get_db
from app.services.locks import RouterLockTimeout

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="WG Control", version="0.1.0")

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.effective_session_secret(),
        session_cookie="wgctl_session",
        max_age=7 * 24 * 3600,
        same_site="lax",
        https_only=settings.session_cookie_secure,
    )

    @app.middleware("http")
    async def security_guard(request, call_next):
        if request.url.path.startswith("/api/") and request.method not in SAFE_METHODS:
            if request.url.path != "/api/auth/login":
                if request.headers.get("x-requested-with") != "wgctl":
                    return JSONResponse({"detail": "CSRF check failed"}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            # Responses may contain one-time private keys/configs: never cache them.
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(RouterLockTimeout)
    async def lock_timeout_handler(request, exc: RouterLockTimeout):
        return JSONResponse({"detail": str(exc) or "Роутер занят другой операцией"}, status_code=503)

    app.include_router(auth.router)
    app.include_router(routers_api.router)
    app.include_router(peers_api.router)
    app.include_router(presets_api.router)
    app.include_router(audit_api.router)
    app.include_router(tools_api.router)

    @app.get("/api/health")
    def health(db: Session = Depends(get_db)):
        try:
            db.execute(text("SELECT 1"))
        except Exception as exc:  # pragma: no cover - depends on DB state
            raise HTTPException(status_code=503, detail="Database unavailable") from exc
        return {"ok": True, "db": True}

    dist = Path(settings.frontend_dist)
    assets_dir = dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="Not found")
        if full_path:
            candidate = (dist / full_path).resolve()
            try:
                candidate.relative_to(dist.resolve())
            except ValueError:
                raise HTTPException(status_code=404, detail="Not found")
            if candidate.is_file():
                return FileResponse(str(candidate))
        index = dist / "index.html"
        if index.is_file():
            return FileResponse(str(index))
        return JSONResponse(
            {
                "message": "WG Control API is running. Frontend build not found.",
                "hint": "Run `npm run build` in frontend/ or use the Docker image.",
                "docs": "/docs",
            }
        )

    return app


app = create_app()
