from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.crypto import encrypt_secret
from app.models.entities import Peer, PeerAllocation, PeerSample, PoolCache, Router, RouterInterface
from app.services import pool, routeros
from app.services.sync import sync_router_peers


def make_router(db, *, import_enabled=True, create="wg-peers"):
    router = Router(
        name="hardening",
        host="127.0.0.1",
        api_port=1,
        username="u",
        password_enc=encrypt_secret("router-secret"),
        create_interface=create,
        pool_name="wg-pool",
        peer_dns=["10.20.0.1"],
        peer_allowed_ips=["0.0.0.0/0"],
        public_endpoint="127.0.0.1:51820",
        online_threshold_s=180,
        inventory_cache={},
    )
    db.add(router)
    db.flush()
    if import_enabled or create:
        db.add(
            RouterInterface(
                router_id=router.id,
                name=create or "wg-other",
                import_enabled=import_enabled,
                create_enabled=bool(create),
            )
        )
    db.add(PoolCache(router_id=router.id, name="wg-pool", ranges=[["10.20.0.2", "10.20.0.52"]]))
    db.commit()
    cache = {
        "interfaces": [{"name": "wg-peers", "mtu": 1420, "listen_port": 51820, "public_key": "SRV"}],
        "pools": [{"name": "wg-pool", "ranges": [["10.20.0.2", "10.20.0.52"]]}],
        "addresses": [{"address": "10.20.0.1/24", "interface": "wg-peers"}],
    }
    return router, cache


def rec(**overrides):
    base = {
        ".id": "*1",
        "interface": "wg-peers",
        "name": "peer9",
        "public-key": "KEY_A",
        "allowed-address": "10.20.0.3/32",
        "comment": "manual",
        "disabled": "false",
        "last-handshake": "10s",
        "rx": "100",
        "tx": "200",
    }
    base.update(overrides)
    return base


def test_imported_disabled_peer_stays_disabled(db, monkeypatch):
    router, cache = make_router(db)
    calls = []
    monkeypatch.setattr(routeros, "set_peer", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(routeros, "list_peer_records", lambda client: [])
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    remote = [rec(disabled="true", comment="manually disabled")]
    sync_router_peers(db, router, object(), remote, cache, now)
    peer = db.scalar(select(Peer))
    assert peer.source == "imported"
    assert peer.observed_state == "disabled"
    assert peer.desired_state == "disabled"
    assert peer.state_explicit is False
    # Next cycle must NOT enable the peer automatically.
    sync_router_peers(db, router, object(), remote, cache, now + timedelta(seconds=20))
    assert calls == []
    db.refresh(peer)
    assert peer.observed_state == "disabled" and peer.desired_state == "disabled"


def test_imported_peer_follows_external_state(db):
    router, cache = make_router(db)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    sync_router_peers(db, router, object(), [rec()], cache, now)
    sync_router_peers(db, router, object(), [rec(disabled="true")], cache, now + timedelta(seconds=20))
    peer = db.scalar(select(Peer))
    assert peer.observed_state == "disabled" and peer.desired_state == "disabled"


def test_revoke_failure_keeps_peer_and_address(db, monkeypatch):
    router, cache = make_router(db)
    peer = Peer(
        id="11111111-1111-1111-1111-111111111111",
        router_id=router.id,
        interface="wg-peers",
        name="p",
        public_key="PUB",
        tag="wgctl:11111111-1111-1111-1111-111111111111",
        allowed_address="10.20.0.2",
        allowed_address_raw="10.20.0.2/32",
        comment="auto:p",
        source="managed",
        desired_state="revoked",
        observed_state="active",
        state_explicit=True,
    )
    db.add(peer)
    db.add(PeerAllocation(router_id=router.id, pool_name="wg-pool", address="10.20.0.2", peer_id=peer.id, state="assigned"))
    db.commit()
    remote = [rec(public_key="PUB", **{"public-key": "PUB", "comment": "wgctl:11111111-1111-1111-1111-111111111111 auto:p", "allowed-address": "10.20.0.2/32"})]

    def failing_remove(client, ros_id):
        raise routeros.RouterOSError("remove failed")

    monkeypatch.setattr(routeros, "remove_peer", failing_remove)
    monkeypatch.setattr(routeros, "list_peer_records", lambda client: remote)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    summary = sync_router_peers(db, router, object(), remote, cache, now)
    db.refresh(peer)
    assert summary["removed"] == 0 and summary["errors"]
    assert peer.observed_state != "revoked" and peer.revoked_at is None
    assert db.scalar(select(PeerAllocation).where(PeerAllocation.peer_id == peer.id)) is not None


def test_revoked_peer_removed_even_if_interface_not_observed(db, monkeypatch):
    router, cache = make_router(db, import_enabled=False, create=None)
    peer = Peer(
        id="11111111-1111-1111-1111-111111111111",
        router_id=router.id,
        interface="wg-old",
        name="old",
        public_key="PUB",
        tag="wgctl:11111111-1111-1111-1111-111111111111",
        allowed_address="10.20.0.2",
        allowed_address_raw="10.20.0.2/32",
        comment="auto:old",
        source="managed",
        desired_state="revoked",
        observed_state="active",
        state_explicit=True,
    )
    db.add(peer)
    db.commit()
    removed = []

    def fake_remove(client, ros_id):
        removed.append(ros_id)

    monkeypatch.setattr(routeros, "remove_peer", fake_remove)
    remote = [rec(interface="wg-old", **{"public-key": "PUB"})]
    monkeypatch.setattr(routeros, "list_peer_records", lambda client: [])
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    summary = sync_router_peers(db, router, object(), remote, cache, now)
    db.refresh(peer)
    assert summary["removed"] == 1 and removed == ["*1"]
    assert peer.observed_state == "revoked"


def test_managed_key_conflict_detected_without_autofix(db, monkeypatch):
    router, cache = make_router(db)
    pid = "11111111-1111-1111-1111-111111111111"
    peer = Peer(
        id=pid,
        router_id=router.id,
        interface="wg-peers",
        name="p",
        public_key="EXPECTED_KEY",
        tag=f"wgctl:{pid}",
        allowed_address="10.20.0.2",
        allowed_address_raw="10.20.0.2/32",
        comment="auto:p",
        source="managed",
        desired_state="active",
        observed_state="active",
        state_explicit=True,
    )
    db.add(peer)
    db.commit()
    calls = []
    monkeypatch.setattr(routeros, "set_peer", lambda *a, **k: calls.append(("set", a, k)))
    monkeypatch.setattr(routeros, "add_peer", lambda *a, **k: calls.append(("add", a, k)))
    monkeypatch.setattr(routeros, "list_peer_records", lambda client: [])
    remote = [rec(**{"public-key": "EVIL_KEY", "comment": f"wgctl:{pid} auto:p", "allowed-address": "10.20.0.2/32"})]
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    summary = sync_router_peers(db, router, object(), remote, cache, now)
    db.refresh(peer)
    assert peer.observed_state == "conflict"
    assert any("Конфликт" in e for e in summary["errors"])
    assert calls == []
    # Conflicting record must not be imported as a separate peer.
    assert len(list(db.scalars(select(Peer)))) == 1


def test_imported_address_change_releases_old_reservation(db):
    router, cache = make_router(db)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    sync_router_peers(db, router, object(), [rec()], cache, now)
    peer = db.scalar(select(Peer))
    assert db.scalar(select(PeerAllocation).where(PeerAllocation.address == "10.20.0.3")) is not None
    sync_router_peers(db, router, object(), [rec(**{"allowed-address": "10.20.0.7/32"})], cache, now + timedelta(seconds=20))
    db.refresh(peer)
    assert peer.allowed_address == "10.20.0.7"
    assert db.scalar(select(PeerAllocation).where(PeerAllocation.address == "10.20.0.3")) is None
    assert db.scalar(select(PeerAllocation).where(PeerAllocation.address == "10.20.0.7")) is not None


def test_pool_reserve_live_records_blocks_existing_peer_address(db):
    router, cache = make_router(db)
    pool.reserve_live_records(db, router, [rec(**{"allowed-address": "10.20.0.2/32"})])
    ip, _ = pool.allocate_address(db, router)
    assert ip == "10.20.0.3"


class FakeSock:
    def __init__(self, payload: bytes):
        self.payload = payload
        self.pos = 0
        self.closed = False

    def settimeout(self, _t):
        pass

    def sendall(self, _data):
        pass

    def recv(self, n):
        chunk = self.payload[self.pos : self.pos + n]
        self.pos += len(chunk)
        return chunk

    def close(self):
        self.closed = True


def _sentence(*words: str) -> bytes:
    return b"".join(routeros._encode_word(w) for w in words) + b"\x00"


def test_routeros_trap_drains_until_done_and_keeps_connection_in_sync():
    payload = (
        _sentence("!trap", "=message=bad thing")
        + _sentence("!done")
        + _sentence("!re", "=name=ok")
        + _sentence("!done")
    )
    client = routeros.RouterOSClient("127.0.0.1", 1, "u", "p")
    sock = FakeSock(payload)
    client._sock = sock
    try:
        client.cmd("/first")
        raise AssertionError("expected RouterOSError")
    except routeros.RouterOSError as exc:
        assert "bad thing" in str(exc)
    # Connection was drained, so the next command reads its own reply.
    records = client.cmd("/second")
    assert records == [{"name": "ok"}]
    assert not sock.closed


def test_routeros_trap_message_is_sanitized():
    msg = routeros._trap_message(["!trap", "=message=line1\nline2\r\n" + "x" * 400])
    assert "\n" not in msg and "\r" not in msg and len(msg) <= 300


def test_overview_excludes_revoked_peers(db):
    from app.core.timeutil import utcnow
    from app.services import stats

    router, _cache = make_router(db)
    active = Peer(router_id=router.id, interface="wg-peers", public_key="A", source="managed", desired_state="active", observed_state="active", online=True, total_rx_bytes=10)
    revoked = Peer(router_id=router.id, interface="wg-peers", public_key="B", source="managed", desired_state="revoked", observed_state="revoked", total_rx_bytes=999)
    db.add_all([active, revoked])
    db.commit()
    db.add(PeerSample(peer_id=revoked.id, ts=utcnow(), rx_bps=100, tx_bps=0, online=False))
    db.commit()
    ov = stats.router_overview(db, router.id, "1h")
    assert ov["total_peers"] == 1
    assert ov["total_rx_bytes"] == 10
    assert [p["id"] for p in ov["top_peers"]] == [active.id]
