import pytest

from app.core.crypto import encrypt_secret
from app.models.entities import Peer, PeerAllocation, PoolCache, Router
from app.services import pool


def make_router(db, ranges):
    router = Router(
        name="test",
        host="127.0.0.1",
        api_port=1,
        username="u",
        password_enc=encrypt_secret("p"),
        pool_name="wg-pool",
        inventory_cache={"addresses": [{"address": "10.20.0.1/24", "interface": "wg-peers"}]},
    )
    db.add(router)
    db.flush()
    db.add(PoolCache(router_id=router.id, name="wg-pool", ranges=ranges))
    db.commit()
    return router


def test_allocate_sequential_and_release(db):
    router = make_router(db, [["10.20.0.2", "10.20.0.4"]])
    ip1, a1 = pool.allocate_address(db, router)
    ip2, a2 = pool.allocate_address(db, router)
    assert (ip1, ip2) == ("10.20.0.2", "10.20.0.3")
    db.commit()
    pool.release_allocation(db, router.id, "peer-x")
    db.delete(a1)
    db.commit()
    ip3, _ = pool.allocate_address(db, router)
    assert ip3 == "10.20.0.2"


def test_allocate_exhausted_and_skips_interface(db):
    router = make_router(db, [["10.20.0.1", "10.20.0.2"]])
    ip, _ = pool.allocate_address(db, router)
    assert ip == "10.20.0.2"  # .1 is interface address
    with pytest.raises(pool.PoolError):
        pool.allocate_address(db, router)


def test_allocate_skips_network_and_broadcast_octets(db):
    router = make_router(db, [["10.20.0.0", "10.20.0.2"]])
    ip, _ = pool.allocate_address(db, router)
    assert ip == "10.20.0.2"


def test_reserve_imported_idempotent(db):
    router = make_router(db, [["10.20.0.2", "10.20.0.5"]])
    peer = Peer(
        id="11111111-1111-1111-1111-111111111111",
        router_id=router.id,
        interface="wg-peers",
        public_key="key",
    )
    db.add(peer)
    db.flush()
    a, conflict = pool.reserve_address_for_peer(db, router, "10.20.0.2", peer)
    b, conflict_b = pool.reserve_address_for_peer(db, router, "10.20.0.2", peer)
    assert a is not None and a.id == b.id and not conflict and not conflict_b
    ip, _ = pool.allocate_address(db, router)
    assert ip == "10.20.0.3"
    # imported address outside pool is still reserved against duplicates
    c, _ = pool.reserve_address_for_peer(db, router, "10.20.0.200", peer)
    assert c is not None and c.pool_name == "imported"
    # conflict is reported when another peer claims the same address
    other = Peer(id="22222222-2222-2222-2222-222222222222", router_id=router.id, interface="wg-peers", public_key="k2")
    db.add(other)
    db.flush()
    _d, conflict_other = pool.reserve_address_for_peer(db, router, "10.20.0.2", other)
    assert conflict_other is True
