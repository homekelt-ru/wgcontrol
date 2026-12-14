import pytest

from app.models.entities import Peer, Router
from app.services.peers import (
    PeerOperationError,
    _unique_peer_name,
    default_comment,
    generate_peer_name,
)


def _router(db, name):
    router = Router(name=name, host="127.0.0.1", api_port=1, username="u", password_enc="x")
    db.add(router)
    db.commit()
    return router.id


def test_generate_peer_name_sequence(db):
    rid = _router(db, "router-1")
    assert generate_peer_name(db, rid) == "peer1"
    db.add(Peer(router_id=rid, interface="wg", public_key="k1", name="peer1"))
    db.add(Peer(router_id=rid, interface="wg", public_key="k2", name="Peer3"))
    db.commit()
    assert generate_peer_name(db, rid) == "peer2"
    db.add(Peer(router_id=rid, interface="wg", public_key="k3", name="peer2"))
    db.commit()
    assert generate_peer_name(db, rid) == "peer4"


def test_unique_peer_name_and_default_comment(db):
    rid = _router(db, "router-2")
    db.add(Peer(router_id=rid, interface="wg", public_key="k1", name="ivan-laptop"))
    db.commit()
    assert _unique_peer_name(db, rid, None) == "peer1"
    assert _unique_peer_name(db, rid, "  petr-phone ") == "petr-phone"
    with pytest.raises(PeerOperationError):
        _unique_peer_name(db, rid, "IVAN-LAPTOP")
    assert default_comment("peer1") == "auto:peer1"
