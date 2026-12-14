from datetime import timedelta

from sqlalchemy import select

from app.core.timeutil import utcnow
from app.models.entities import Peer, PeerSample, PeerSample1m, Router
from app.services import stats


def make_peer(db):
    router = Router(name="r", host="127.0.0.1", api_port=1, username="u", password_enc="x")
    db.add(router)
    db.flush()
    peer = Peer(
        router_id=router.id,
        interface="wg-peers",
        public_key="PUB",
        source="managed",
        total_rx_bytes=5000,
        total_tx_bytes=7000,
        rx_bytes=123,
        tx_bytes=456,
    )
    db.add(peer)
    db.commit()
    return router, peer


def test_rollup_and_retention(db):
    router, peer = make_peer(db)
    now = utcnow()
    # Recent samples inside rollup window (now - 10 min .. now - 5 min)
    base = (now - timedelta(minutes=10)).replace(second=0, microsecond=0)
    for i in range(3):
        db.add(
            PeerSample(
                peer_id=peer.id,
                ts=base + timedelta(seconds=20 * i),
                rx_bps=100.0 * (i + 1),
                tx_bps=10.0,
                online=i != 1,
                handshake_age_s=30,
            )
        )
    # Old raw sample > 24h and old 1m sample > 24h
    db.add(PeerSample(peer_id=peer.id, ts=now - timedelta(hours=25), rx_bps=1, tx_bps=1, online=True))
    db.add(
        PeerSample1m(
            peer_id=peer.id,
            ts=(now - timedelta(hours=25)).replace(second=0, microsecond=0),
            rx_bps_avg=1,
            rx_bps_max=1,
            tx_bps_avg=1,
            tx_bps_max=1,
            online_ratio=1,
        )
    )
    db.commit()

    stats.rollup_and_cleanup(db, now)
    raw = list(db.scalars(select(PeerSample).order_by(PeerSample.ts)))
    assert len(raw) == 3  # old sample removed
    buckets = list(db.scalars(select(PeerSample1m).order_by(PeerSample1m.ts)))
    assert len(buckets) == 1
    b = buckets[0]
    assert abs(b.rx_bps_avg - 200.0) < 0.01
    assert abs(b.rx_bps_max - 300.0) < 0.01
    assert abs(b.online_ratio - 2 / 3) < 0.01


def test_clear_stats_resets_totals_and_samples(db):
    router, peer = make_peer(db)
    now = utcnow()
    db.add(PeerSample(peer_id=peer.id, ts=now, rx_bps=5, tx_bps=6, online=True))
    db.add(PeerSample(peer_id="other", ts=now, rx_bps=5, tx_bps=6, online=True))
    db.commit()

    stats.clear_stats(db, peer_ids=[peer.id], reset_totals=True)
    db.commit()
    db.refresh(peer)
    assert peer.total_rx_bytes == 0 and peer.total_tx_bytes == 0
    assert peer.rx_bytes == 123 and peer.tx_bytes == 456  # raw counters baseline preserved
    assert list(db.scalars(select(PeerSample).where(PeerSample.peer_id == peer.id))) == []
    assert len(list(db.scalars(select(PeerSample).where(PeerSample.peer_id == "other")))) == 1


def test_series_and_overview(db):
    router, peer = make_peer(db)
    now = utcnow()
    db.add(PeerSample(peer_id=peer.id, ts=now - timedelta(minutes=1), rx_bps=10, tx_bps=20, online=True))
    db.add(PeerSample(peer_id=peer.id, ts=now, rx_bps=30, tx_bps=40, online=True))
    db.commit()
    series = stats.peer_series(db, peer, "1h")
    assert series["granularity"] == "raw"
    assert len(series["points"]) == 2
    series24 = stats.peer_series(db, peer, "24h")
    assert series24["granularity"] == "1m"
    overview = stats.router_overview(db, router.id, "1h")
    assert overview["total_peers"] == 1
    assert len(overview["series"]) >= 1
    assert overview["top_peers"][0]["id"] == peer.id
