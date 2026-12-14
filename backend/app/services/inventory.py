from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import PoolCache, Router
from app.services import routeros


def refresh_inventory(db: Session, router: Router, client: routeros.RouterOSClient) -> dict[str, Any]:
    """Fetch live interfaces, pools and addresses; update router cache and version."""
    resource = routeros.get_resource(client)
    interfaces = routeros.list_wireguard_interfaces(client)
    pools = routeros.list_pools(client)
    addresses = routeros.list_addresses(client)

    fetched_at = datetime.now(timezone.utc).isoformat()
    cache = {
        "interfaces": interfaces,
        "pools": pools,
        "addresses": addresses,
        "fetched_at": fetched_at,
    }
    router.inventory_cache = cache
    router.router_version = resource.get("version")
    router.identity = resource.get("identity") or None
    router.last_sync_at = datetime.now(timezone.utc)

    existing_pools = {p.name: p for p in db.scalars(select(PoolCache).where(PoolCache.router_id == router.id))}
    seen: set[str] = set()
    now = datetime.now(timezone.utc)
    for pool in pools:
        seen.add(pool["name"])
        cached = existing_pools.get(pool["name"])
        if cached is None:
            db.add(
                PoolCache(
                    router_id=router.id,
                    name=pool["name"],
                    ranges=pool["ranges"],
                    fetched_at=now,
                )
            )
        else:
            cached.ranges = pool["ranges"]
            cached.fetched_at = now
    for name, cached in existing_pools.items():
        if name not in seen:
            db.delete(cached)
    db.flush()
    return cache


def validate_configured(router: Router, cache: dict[str, Any]) -> list[str]:
    """Return human readable configuration issues against the live inventory."""
    issues: list[str] = []
    ifaces = {i["name"] for i in cache.get("interfaces", [])}
    pools = {p["name"] for p in cache.get("pools", [])}

    import_names = [ri.name for ri in router.interfaces if ri.import_enabled]
    for name in import_names:
        if name not in ifaces:
            issues.append(f"Интерфейс импорта '{name}' не найден на роутере")
    if router.create_interface:
        if router.create_interface not in ifaces:
            issues.append(f"Интерфейс создания '{router.create_interface}' не найден на роутере")
        if not router.pool_name:
            issues.append("Не указан пул для выдачи адресов")
        elif router.pool_name not in pools:
            issues.append(f"Пул '{router.pool_name}' не найден на роутере")
    return issues


def find_interface(cache: dict[str, Any], name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    for iface in cache.get("interfaces", []):
        if iface["name"] == name:
            return iface
    return None


def find_pool(cache: dict[str, Any], name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    for pool in cache.get("pools", []):
        if pool["name"] == name:
            return pool
    return None


def interface_addresses(cache: dict[str, Any], interface: str | None) -> list[str]:
    if not interface:
        return []
    result = []
    for addr in cache.get("addresses", []):
        if addr.get("interface") == interface and not addr.get("disabled"):
            result.append(addr.get("address", ""))
    return result


def observed_peer_interfaces(router: Router) -> set[str]:
    names = {ri.name for ri in router.interfaces if ri.import_enabled}
    if router.create_interface:
        names.add(router.create_interface)
    return names
