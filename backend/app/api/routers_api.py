from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_router_or_404, require_user
from app.api.serializers import serialize_router
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.db import get_db
from app.models.entities import Peer, PeerSample, PeerSample1m, Router, RouterInterface
from app.schemas.payloads import RouterCreateIn, RouterUpdateIn, StatsClearIn, TestConnectionIn
from app.services import audit, inventory, routeros, stats
from app.services.locks import router_lock
from app.services.routeros import RouterOSError
from app.services.sync import poll_router

router = APIRouter(prefix="/api/routers", tags=["routers"])


def _clean_names(names: list[str] | None) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for n in names or []:
        n = (n or "").strip()
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _replace_interfaces(db: Session, router: Router, import_names: list[str], create_interface: str | None) -> None:
    import_names = _clean_names(import_names)
    create = (create_interface or "").strip() or None
    db.execute(delete(RouterInterface).where(RouterInterface.router_id == router.id))
    db.flush()
    names = list(import_names)
    if create and create not in names:
        names.append(create)
    for name in names:
        db.add(
            RouterInterface(
                router_id=router.id,
                name=name,
                import_enabled=name in import_names,
                create_enabled=(name == create),
            )
        )
    router.create_interface = create
    db.flush()


def _connect_and_refresh(db: Session, router: Router, *, validate: bool = True) -> dict[str, Any] | None:
    """Try to refresh inventory. Returns inventory on success, None if unreachable.

    Mutates ``router`` but never commits - the caller owns the transaction and audit.
    Raises HTTPException(422) when the router is reachable but configured names are invalid.
    """
    client = routeros.build_client(router)
    try:
        client.connect()
    except RouterOSError as exc:
        router.status = "error"
        router.last_error = str(exc)[:500]
        return None
    try:
        cache = inventory.refresh_inventory(db, router, client)
        issues = inventory.validate_configured(router, cache)
        if validate and issues:
            raise HTTPException(status_code=422, detail="; ".join(issues))
        router.status = "error" if issues else "ok"
        router.last_error = "; ".join(issues)[:500] if issues else None
        return cache
    except RouterOSError as exc:
        router.status = "error"
        router.last_error = str(exc)[:500]
        return None
    finally:
        client.close()


@router.get("")
def list_routers(db: Session = Depends(get_db), user: str = Depends(require_user)):
    routers = list(db.scalars(select(Router).order_by(Router.created_at)))
    return [serialize_router(db, r) for r in routers]


@router.post("", status_code=201)
def create_router(payload: RouterCreateIn, db: Session = Depends(get_db), user: str = Depends(require_user)):
    existing = db.scalar(select(Router).where(Router.name == payload.name))
    if existing is not None:
        raise HTTPException(status_code=409, detail="Роутер с таким именем уже существует")
    router = Router(
        name=payload.name,
        host=payload.host,
        api_port=payload.api_port,
        use_tls=payload.use_tls,
        tls_verify=payload.tls_verify,
        transport="binary",
        username=payload.username,
        password_enc=encrypt_secret(payload.password),
        enabled=payload.enabled,
        poll_interval_s=payload.poll_interval_s,
        create_interface=None,
        pool_name=payload.pool_name,
        peer_dns=_clean_names(payload.peer_dns),
        public_endpoint=payload.public_endpoint,
        peer_allowed_ips=_clean_names(payload.peer_allowed_ips) or ["0.0.0.0/0", "::/0"],
        peer_keepalive_s=payload.peer_keepalive_s,
        psk_enabled=payload.psk_enabled,
        online_threshold_s=payload.online_threshold_s,
        status="unknown",
    )
    db.add(router)
    try:
        db.flush()
        _replace_interfaces(db, router, payload.import_interfaces, payload.create_interface)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Конфликт уникальности имени или интерфейсов") from exc

    try:
        _connect_and_refresh(db, router, validate=True)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    audit.log_audit(
        db,
        actor=user,
        action="router.create",
        router_id=router.id,
        details={"name": router.name, "host": router.host},
    )
    db.commit()
    db.refresh(router)
    return serialize_router(db, router)


@router.get("/{router_id}")
def get_router(router_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    router = get_router_or_404(db, router_id)
    return serialize_router(db, router)


@router.put("/{router_id}")
def update_router(
    router_id: str, payload: RouterUpdateIn, db: Session = Depends(get_db), user: str = Depends(require_user)
):
    with router_lock(db, router_id):
        router = db.get(Router, router_id)
        if router is None:
            raise HTTPException(status_code=404, detail="Роутер не найден")
        db.refresh(router)
        data = payload.model_dump(exclude_unset=True)

        if "name" in data and data["name"] is not None:
            data["name"] = data["name"].strip()
            other = db.scalar(select(Router).where(Router.name == data["name"], Router.id != router.id))
            if other is not None:
                raise HTTPException(status_code=409, detail="Роутер с таким именем уже существует")

        password = data.pop("password", None)
        import_names = data.pop("import_interfaces", None)
        create_interface = data.get("create_interface") if "create_interface" in data else router.create_interface
        if "create_interface" in data:
            val = data.pop("create_interface")
            data["create_interface"] = (val.strip() or None) if isinstance(val, str) else None

        proposed_host = data.get("host", router.host)
        proposed_port = data.get("api_port", router.api_port)
        proposed_tls = data.get("use_tls", router.use_tls)
        proposed_verify = data.get("tls_verify", router.tls_verify)
        proposed_user = data.get("username", router.username)
        connection_changed = (
            proposed_host != router.host
            or proposed_port != router.api_port
            or proposed_tls != router.use_tls
            or proposed_verify != router.tls_verify
            or proposed_user != router.username
        )
        if connection_changed and not password:
            raise HTTPException(
                status_code=422,
                detail="При изменении параметров подключения (host, порт, TLS, пользователь) введите пароль заново",
            )

        for key, value in data.items():
            if key in ("pool_name", "public_endpoint"):
                setattr(router, key, value)
            elif key in ("peer_dns", "peer_allowed_ips") and value is not None:
                setattr(router, key, _clean_names(value))
            elif value is not None:
                setattr(router, key, value)
        if password:
            router.password_enc = encrypt_secret(password)

        try:
            if import_names is not None or "create_interface" in payload.model_fields_set:
                _replace_interfaces(
                    db,
                    router,
                    import_names
                    if import_names is not None
                    else [ri.name for ri in router.interfaces if ri.import_enabled],
                    create_interface,
                )
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(status_code=409, detail="Конфликт уникальности настроек роутера") from exc

        try:
            _connect_and_refresh(db, router, validate=True)
        except HTTPException:
            db.rollback()
            raise
        audit.log_audit(
            db,
            actor=user,
            action="router.update",
            router_id=router.id,
            details={"fields": sorted(list(payload.model_fields_set))},
        )
        db.commit()
        db.refresh(router)
        return serialize_router(db, router)


@router.delete("/{router_id}")
def delete_router(
    router_id: str,
    force: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: str = Depends(require_user),
):
    with router_lock(db, router_id):
        router = db.get(Router, router_id)
        if router is None:
            raise HTTPException(status_code=404, detail="Роутер не найден")
        db.refresh(router)
        peers = list(db.scalars(select(Peer).where(Peer.router_id == router.id)))
        pending = [p for p in peers if p.desired_state != p.observed_state]
        if pending and not force:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Есть неприменённые операции с пирами ({len(pending)}): отзыв/отключение ещё не выполнены "
                    "на роутере. Синхронизируйте роутер или удалите принудительно."
                ),
            )
        peer_ids = [p.id for p in peers]
        if peer_ids:
            db.execute(
                delete(PeerSample).where(PeerSample.peer_id.in_(peer_ids)),
                execution_options={"synchronize_session": False},
            )
            db.execute(
                delete(PeerSample1m).where(PeerSample1m.peer_id.in_(peer_ids)),
                execution_options={"synchronize_session": False},
            )
        name = router.name
        audit.log_audit(
            db,
            actor=user,
            action="router.delete",
            details={"name": name, "router_id": router_id, "force": force, "pending_operations": len(pending)},
        )
        db.delete(router)
        db.commit()
        return {"ok": True}


@router.post("/test")
def test_connection(payload: TestConnectionIn, db: Session = Depends(get_db), user: str = Depends(require_user)):
    password = payload.password
    host = (payload.host or "").strip()
    username = (payload.username or "").strip()
    port = payload.api_port
    use_tls = payload.use_tls
    tls_verify = payload.tls_verify

    if payload.router_id:
        saved = db.get(Router, payload.router_id)
        if saved is None:
            raise HTTPException(status_code=404, detail="Роутер не найден")
        if not host:
            # Saved-router test: reuse stored connection settings and password.
            host = saved.host
            port = saved.api_port
            use_tls = saved.use_tls
            tls_verify = bool(getattr(saved, "tls_verify", True))
            username = username or saved.username
            password = password or decrypt_secret(saved.password_enc)
        else:
            username = username or saved.username
            if not password:
                # Never send a stored password to a different connection target.
                if (
                    host != saved.host
                    or port != saved.api_port
                    or use_tls != saved.use_tls
                    or tls_verify != bool(getattr(saved, "tls_verify", True))
                    or username != saved.username
                ):
                    return {
                        "ok": False,
                        "error": "Параметры подключения отличаются от сохранённых — введите пароль заново",
                    }
                password = decrypt_secret(saved.password_enc)

    if not host or not username or not password:
        return {"ok": False, "error": "Укажите хост, пользователя и пароль"}
    client = routeros.RouterOSClient(
        host=host,
        port=port,
        username=username,
        password=password,
        use_tls=use_tls,
        tls_verify=tls_verify,
    )
    try:
        client.connect()
        resource = routeros.get_resource(client)
        interfaces = routeros.list_wireguard_interfaces(client)
        pools = routeros.list_pools(client)
        addresses = routeros.list_addresses(client)
        return {
            "ok": True,
            "error": None,
            "version": resource.get("version"),
            "identity": resource.get("identity"),
            "board": resource.get("board"),
            "interfaces": interfaces,
            "pools": pools,
            "addresses": addresses,
        }
    except RouterOSError as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        client.close()


@router.post("/{router_id}/test")
def test_saved_router(router_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    router = get_router_or_404(db, router_id)
    return test_connection(TestConnectionIn(router_id=router.id), db=db, user=user)


@router.get("/{router_id}/interfaces")
def live_interfaces(router_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    router = get_router_or_404(db, router_id)
    client = routeros.build_client(router)
    try:
        client.connect()
        return routeros.list_wireguard_interfaces(client)
    except RouterOSError as exc:
        raise HTTPException(status_code=502, detail=f"Роутер недоступен: {exc}") from exc
    finally:
        client.close()


@router.get("/{router_id}/pools")
def live_pools(router_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    router = get_router_or_404(db, router_id)
    client = routeros.build_client(router)
    try:
        client.connect()
        return routeros.list_pools(client)
    except RouterOSError as exc:
        raise HTTPException(status_code=502, detail=f"Роутер недоступен: {exc}") from exc
    finally:
        client.close()


@router.post("/{router_id}/sync")
def sync_router(router_id: str, db: Session = Depends(get_db), user: str = Depends(require_user)):
    router = get_router_or_404(db, router_id)
    try:
        summary = poll_router(db, router)
    except RouterOSError as exc:
        raise HTTPException(status_code=502, detail=f"Роутер недоступен: {exc}") from exc
    db.refresh(router)
    return {"ok": True, "summary": summary, "router": serialize_router(db, router)}


@router.post("/{router_id}/stats/clear")
def clear_router_stats(
    router_id: str, payload: StatsClearIn | None = None, db: Session = Depends(get_db), user: str = Depends(require_user)
):
    router = get_router_or_404(db, router_id)
    reset_totals = payload.reset_totals if payload is not None else True
    affected = stats.clear_stats(db, router_id=router.id, reset_totals=reset_totals)
    audit.log_audit(
        db,
        actor=user,
        action="stats.clear_router",
        router_id=router.id,
        details={"peers": affected, "reset_totals": reset_totals},
    )
    db.commit()
    return {"ok": True, "affected_peers": affected}


@router.post("/stats/clear-all")
@router.post("/stats/clear")
def clear_all_stats(
    payload: StatsClearIn | None = None, db: Session = Depends(get_db), user: str = Depends(require_user)
):
    reset_totals = payload.reset_totals if payload is not None else True
    affected = stats.clear_stats(db, reset_totals=reset_totals)
    audit.log_audit(db, actor=user, action="stats.clear_all", details={"peers": affected, "reset_totals": reset_totals})
    db.commit()
    return {"ok": True, "affected_peers": affected}
