from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models.entities import Peer, PeerAllocation, PeerSample, PoolCache, Router, RouterInterface
from app.services import routeros
from app.services.sync import sync_router_peers


def make_router(db):
    router = Router(
        name="test",
        host="127.0.0.1",
        api_port=1,
        username="u",
        password_enc="x",
        create_interface="wg-peers",
        pool_name="wg-pool",
        peer_dns=["10.20.0.1"],
        peer_allowed_ips=["0.0.0.0/0"],
        public_endpoint="127.0.0.1:51820",
        online_threshold_s=180,
        inventory_cache={},
    )
    db.add(router)
    db.flush()
    db.add(RouterInterface(router_id=router.id, name="wg-peers", import_enabled=True, create_enabled=True))
    db.add(PoolCache(router_id=router.id, name="wg-pool", ranges=[["10.20.0.2", "10.20.0.52"]]))
    db.commit()
    cache = {
        "interfaces": [{"name": "wg-peers", "mtu": 1420, "listen_port": 51820, "public_key": "SRV"}],
        "pools": [{"name": "wg-pool", "ranges": [["10.20.0.2", "10.20.0.52"]]}],
        "addresses": [{"address": "10.20.0.1/24", "interface": "wg-peers"}],
    }
    return router, cache


def remote_record(**overrides):
    rec = {
        ".id": "*1",
        "interface": "wg-peers",
        "name": "peer6",
        "public-key": "KEY_A",
        "allowed-address": "10.20.0.3/32",
        "comment": "manual",
        "disabled": "false",
        "last-handshake": "10s",
        "rx": "100",
        "tx": "200",
    }
    rec.update(overrides)
    return rec


def test_import_telemetry_online_and_totals(db):
    router, cache = make_router(db)
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    summary = sync_router_peers(db, router, object(), [remote_record()], cache, now)
    assert summary["imported"] == 1
    peer = db.scalar(select(Peer))
    assert peer.source == "imported" and peer.allowed_address == "10.20.0.3"
    assert peer.name == "peer6"
    assert peer.online is True
    assert peer.total_rx_bytes == 0  # baseline on first observation
    alloc = db.scalar(select(PeerAllocation).where(PeerAllocation.peer_id == peer.id))
    assert alloc is not None and alloc.address == "10.20.0.3"

    now2 = now + timedelta(seconds=20)
    sync_router_peers(db, router, object(), [remote_record(**{"rx": "1100", "tx": "300", "last-handshake": "25s"})], cache, now2)
    db.refresh(peer)
    assert peer.rx_bps == 50.0
    assert peer.tx_bps == 5.0
    assert peer.total_rx_bytes == 1000
    assert peer.total_tx_bytes == 100
    assert peer.online is True

    now3 = now2 + timedelta(seconds=20)
    sync_router_peers(db, router, object(), [remote_record(**{"rx": "1100", "tx": "300", "last-handshake": "500s"})], cache, now3)
    db.refresh(peer)
    assert peer.online is False
    assert peer.last_handshake_age_s == 500
    assert db.scalars(select(PeerSample)).all() and len(db.scalars(select(PeerSample)).all()) == 3


def test_imported_missing_marked(db):
    router, cache = make_router(db)
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    sync_router_peers(db, router, object(), [remote_record()], cache, now)
    sync_router_peers(db, router, object(), [], cache, now + timedelta(seconds=20))
    peer = db.scalar(select(Peer))
    assert peer.observed_state == "missing"
    assert peer.online is False


def test_managed_recreated_disabled_and_revoked(db, monkeypatch):
    router, cache = make_router(db)
    peer = Peer(
        id="11111111-1111-1111-1111-111111111111",
        router_id=router.id,
        interface="wg-peers",
        public_key="PUB1",
        tag="wgctl:11111111-1111-1111-1111-111111111111",
        allowed_address="10.20.0.2",
        allowed_address_raw="10.20.0.2/32",
        source="managed",
        desired_state="active",
        observed_state="missing",
    )
    db.add(peer)
    db.add(PeerAllocation(router_id=router.id, pool_name="wg-pool", address="10.20.0.2", peer_id=peer.id, state="assigned"))
    db.commit()

    records: list[dict] = []
    calls = {"add": [], "set": [], "remove": []}

    def fake_add(client, **kwargs):
        calls["add"].append(kwargs)
        records.append(
            remote_record(**{
                ".id": "*9",
                "name": kwargs.get("name") or "peer6",
                "public-key": kwargs["public_key"],
                "allowed-address": kwargs["allowed_address"],
                "comment": kwargs.get("comment", ""),
                "disabled": "true" if kwargs.get("disabled") else "false",
            })
        )

    def fake_set(client, ros_id, **fields):
        calls["set"].append((ros_id, fields))
        for rec in records:
            if rec[".id"] == ros_id:
                if "disabled" in fields:
                    rec["disabled"] = "true" if fields["disabled"] else "false"
                if "allowed_address" in fields:
                    rec["allowed-address"] = fields["allowed_address"]
                if "public_key" in fields:
                    rec["public-key"] = fields["public_key"]
                if "name" in fields:
                    rec["name"] = fields["name"]

    def fake_remove(client, ros_id):
        calls["remove"].append(ros_id)
        records[:] = [r for r in records if r[".id"] != ros_id]

    monkeypatch.setattr(routeros, "add_peer", fake_add)
    monkeypatch.setattr(routeros, "set_peer", fake_set)
    monkeypatch.setattr(routeros, "remove_peer", fake_remove)
    monkeypatch.setattr(routeros, "list_peer_records", lambda client: [dict(r) for r in records])

    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    summary = sync_router_peers(db, router, object(), records, cache, now)
    assert summary["recreated"] == 1
    assert len(calls["add"]) == 1
    assert calls["add"][0]["allowed_address"] == "10.20.0.2/32"
    # Legacy managed peer without a name gets a generated one (peer1) and default comment
    assert calls["add"][0]["name"] == "peer1"
    db.refresh(peer)
    assert peer.name == "peer1"
    assert peer.comment == "auto:peer1"

    # Drift: disabled and renamed on router while desired active
    records[0]["disabled"] = "true"
    records[0]["name"] = "someone-renamed"
    sync_router_peers(db, router, object(), records, cache, now + timedelta(seconds=20))
    assert any(fields.get("disabled") is False for _, fields in calls["set"])
    assert any(fields.get("name") == "peer1" for _, fields in calls["set"])
    db.refresh(peer)
    assert peer.observed_state == "active"

    # Desired disabled -> set disabled
    peer.desired_state = "disabled"
    db.commit()
    sync_router_peers(db, router, object(), records, cache, now + timedelta(seconds=40))
    assert any(fields.get("disabled") is True for _, fields in calls["set"])
    db.refresh(peer)
    assert peer.observed_state == "disabled"

    # Revoked -> removed and allocation released
    peer.desired_state = "revoked"
    db.commit()
    sync_router_peers(db, router, object(), records, cache, now + timedelta(seconds=60))
    assert calls["remove"] == ["*9"]
    db.refresh(peer)
    assert peer.observed_state == "revoked"
    assert db.scalar(select(PeerAllocation).where(PeerAllocation.peer_id == peer.id)) is None
