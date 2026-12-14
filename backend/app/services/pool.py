from __future__ import annotations

import ipaddress
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Peer, PeerAllocation, PoolCache, Router
from app.services import inventory


class PoolError(Exception):
    pass


def _iter_pool_addresses(ranges: list[list[str]]):
    for start_s, end_s in ranges:
        try:
            start = ipaddress.IPv4Address(start_s)
            end = ipaddress.IPv4Address(end_s)
        except ValueError:
            continue
        cur = int(start)
        end_i = int(end)
        while cur <= end_i:
            yield str(ipaddress.IPv4Address(cur))
            cur += 1


def addresses_in_pool(ranges: list[list[str]], address: str) -> bool:
    try:
        target = int(ipaddress.IPv4Address(address))
    except ValueError:
        return False
    for start_s, end_s in ranges:
        try:
            start = int(ipaddress.IPv4Address(start_s))
            end = int(ipaddress.IPv4Address(end_s))
        except ValueError:
            continue
        if start <= target <= end:
            return True
    return False


def refresh_pool_cache(db: Session, router: Router, pool: dict[str, Any]) -> PoolCache:
    cached = db.scalar(
        select(PoolCache).where(PoolCache.router_id == router.id, PoolCache.name == pool["name"])
    )
    if cached is None:
        cached = PoolCache(router_id=router.id, name=pool["name"], ranges=pool["ranges"])
        db.add(cached)
    else:
        cached.ranges = pool["ranges"]
    db.flush()
    return cached


def get_pool_ranges(db: Session, router: Router, pool_name: str | None = None) -> list[list[str]]:
    name = pool_name or router.pool_name
    if not name:
        raise PoolError("Пул адресов не настроен")
    cached = db.scalar(select(PoolCache).where(PoolCache.router_id == router.id, PoolCache.name == name))
    if cached is None:
        pool = inventory.find_pool(router.inventory_cache or {}, name)
        if pool is None:
            raise PoolError(f"Пул '{name}' не найден на роутере")
        cached = refresh_pool_cache(db, router, pool)
    return cached.ranges or []


def excluded_addresses(db: Session, router: Router) -> set[str]:
    excluded: set[str] = set()
    for addr in db.scalars(select(PeerAllocation.address).where(PeerAllocation.router_id == router.id)):
        excluded.add(addr)
    # Interface addresses (and their subnet network/broadcast) must never be handed out.
    for addr in (router.inventory_cache or {}).get("addresses", []):
        raw = addr.get("address", "")
        if not raw:
            continue
        try:
            iface = ipaddress.ip_interface(raw)
        except ValueError:
            continue
        excluded.add(str(iface.ip))
        if iface.version == 4 and iface.network.prefixlen < 31:
            excluded.add(str(iface.network.network_address))
            excluded.add(str(iface.network.broadcast_address))
    return excluded


def allocate_address(db: Session, router: Router, pool_name: str | None = None) -> tuple[str, PeerAllocation]:
    name = pool_name or router.pool_name
    ranges = get_pool_ranges(db, router, name)
    if not ranges:
        raise PoolError(f"Пул '{name}' пуст")
    excluded = excluded_addresses(db, router)
    for candidate in _iter_pool_addresses(ranges):
        if candidate in excluded:
            continue
        allocation = PeerAllocation(
            router_id=router.id,
            pool_name=name or "",
            address=candidate,
            state="reserved",
        )
        db.add(allocation)
        db.flush()
        return candidate, allocation
    raise PoolError(f"В пуле '{name}' нет свободных адресов")


def reserve_address_for_peer(
    db: Session, router: Router, address: str | None, peer: Peer | None
) -> tuple[PeerAllocation | None, bool]:
    """Reserve an address observed on the router (idempotent).

    Returns (allocation, conflict) where conflict=True means the address is already
    assigned to a different peer.
    """
    if not address:
        return None, False
    try:
        parsed = ipaddress.IPv4Address(address)
    except ValueError:
        return None, False
    addr = str(parsed)
    existing = db.scalar(
        select(PeerAllocation).where(
            PeerAllocation.router_id == router.id,
            PeerAllocation.address == addr,
        )
    )
    if existing is not None:
        if peer is not None:
            if existing.peer_id is None:
                existing.peer_id = peer.id
                existing.state = "assigned"
            elif existing.peer_id != peer.id:
                return existing, True
        return existing, False
    pool_name = router.pool_name or ""
    ranges: list[list[str]] = []
    try:
        ranges = get_pool_ranges(db, router, pool_name) if pool_name else []
    except PoolError:
        ranges = []
    in_pool = addresses_in_pool(ranges, addr)
    allocation = PeerAllocation(
        router_id=router.id,
        pool_name=pool_name if in_pool else "imported",
        address=addr,
        peer_id=peer.id if peer is not None else None,
        state="assigned" if peer is not None else "reserved",
    )
    db.add(allocation)
    db.flush()
    return allocation, False


def reserve_live_records(db: Session, router: Router, records: list[dict]) -> None:
    """Reserve addresses of peers currently present on the router (before allocation)."""
    from app.services.routeros import parse_routeros_addresses

    for rec in records:
        hosts, _raw, primary = parse_routeros_addresses(rec.get("allowed-address"))
        candidates = [h for h in hosts if ":" not in h]
        if primary and primary not in candidates:
            candidates.append(primary)
        for host in candidates:
            reserve_address_for_peer(db, router, host, None)


def release_address_for_peer(db: Session, router_id: str, peer_id: str, address: str) -> None:
    allocation = db.scalar(
        select(PeerAllocation).where(
            PeerAllocation.router_id == router_id,
            PeerAllocation.peer_id == peer_id,
            PeerAllocation.address == address,
        )
    )
    if allocation is not None:
        db.delete(allocation)
        db.flush()


def release_allocation(db: Session, router_id: str, peer_id: str) -> None:
    for allocation in db.scalars(
        select(PeerAllocation).where(
            PeerAllocation.router_id == router_id,
            PeerAllocation.peer_id == peer_id,
        )
    ):
        db.delete(allocation)
    db.flush()


def release_unassigned(db: Session, router_id: str, peer_id: str) -> None:
    """Delete reservations that were made for a peer that failed to be created."""
    release_allocation(db, router_id, peer_id)
