from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import ensure_utc, iso, utcnow
from app.models.entities import Peer, PeerSample, PeerSample1m, Router
from app.services.locks import stats_lock

RANGES: dict[str, int] = {"1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600}


class StatsError(Exception):
    pass


def range_seconds(range_key: str | None) -> int:
    key = (range_key or "1h").lower()
    if key not in RANGES:
        raise StatsError(f"Неизвестный диапазон: {range_key}")
    return RANGES[key]


def _floor_minute(dt: datetime) -> datetime:
    d = ensure_utc(dt)
    return d.replace(second=0, microsecond=0)


def rollup_and_cleanup(db: Session, now: datetime | None = None) -> None:
    """Build 1-minute aggregates (including missed intervals) and enforce 24h retention."""
    if now is None:
        now = utcnow()
    now = ensure_utc(now)
    retention = timedelta(hours=get_settings().stats_retention_hours)
    cutoff = now - retention

    with stats_lock(db):
        last_bucket = db.scalar(select(func.max(PeerSample1m.ts)))
        default_start = now - timedelta(minutes=15)
        if last_bucket is not None:
            last_b = ensure_utc(last_bucket)
            # Fill gaps if the worker was stopped for a while, but never beyond retention.
            candidate = last_b + timedelta(minutes=1)
            start_calc = min(default_start, candidate)
        else:
            start_calc = cutoff
        start_floor = _floor_minute(max(cutoff, start_calc))
        end_floor = _floor_minute(now - timedelta(minutes=1))

        if end_floor >= start_floor:
            samples = list(
                db.scalars(
                    select(PeerSample).where(
                        PeerSample.ts >= start_floor,
                        PeerSample.ts < end_floor + timedelta(minutes=1),
                    )
                )
            )
            buckets: dict[tuple[str, datetime], list[PeerSample]] = defaultdict(list)
            for sample in samples:
                bucket = _floor_minute(sample.ts)
                buckets[(sample.peer_id, bucket)].append(sample)

            db.execute(
                delete(PeerSample1m).where(
                    PeerSample1m.ts >= start_floor,
                    PeerSample1m.ts <= end_floor,
                ),
                execution_options={"synchronize_session": False},
            )
            for (peer_id, bucket), group in buckets.items():
                n = len(group)
                ages = [s.handshake_age_s for s in group if s.handshake_age_s is not None]
                db.add(
                    PeerSample1m(
                        peer_id=peer_id,
                        ts=bucket,
                        rx_bps_avg=sum(s.rx_bps for s in group) / n,
                        rx_bps_max=max(s.rx_bps for s in group),
                        tx_bps_avg=sum(s.tx_bps for s in group) / n,
                        tx_bps_max=max(s.tx_bps for s in group),
                        online_ratio=sum(1 for s in group if s.online) / n,
                        handshake_age_avg=(sum(ages) / len(ages)) if ages else None,
                    )
                )

        db.execute(
            delete(PeerSample).where(PeerSample.ts < cutoff),
            execution_options={"synchronize_session": False},
        )
        db.execute(
            delete(PeerSample1m).where(PeerSample1m.ts < cutoff),
            execution_options={"synchronize_session": False},
        )
        db.commit()


def clear_stats(
    db: Session,
    *,
    peer_ids: list[str] | None = None,
    router_id: str | None = None,
    reset_totals: bool = True,
) -> int:
    """Delete time-series and optionally reset totals. Serialized with rollup."""
    with stats_lock(db):
        if peer_ids is None and router_id is None:
            target_ids = list(db.scalars(select(Peer.id)))
        elif peer_ids is not None:
            target_ids = peer_ids
        else:
            target_ids = list(db.scalars(select(Peer.id).where(Peer.router_id == router_id)))

        if not target_ids:
            return 0

        db.execute(
            delete(PeerSample).where(PeerSample.peer_id.in_(target_ids)),
            execution_options={"synchronize_session": False},
        )
        db.execute(
            delete(PeerSample1m).where(PeerSample1m.peer_id.in_(target_ids)),
            execution_options={"synchronize_session": False},
        )
        if reset_totals:
            peers = list(db.scalars(select(Peer).where(Peer.id.in_(target_ids))))
            for peer in peers:
                peer.total_rx_bytes = 0
                peer.total_tx_bytes = 0
                peer.rx_bps = 0.0
                peer.tx_bps = 0.0
        db.commit()
        return len(target_ids)


def _point(ts, rx_bps: float, tx_bps: float, online: bool) -> dict[str, Any]:
    t = ensure_utc(ts)
    return {
        "t": t.timestamp(),
        "ts": iso(t),
        "rx_bps": round(float(rx_bps or 0.0), 2),
        "tx_bps": round(float(tx_bps or 0.0), 2),
        "online": bool(online),
    }


def peer_series(db: Session, peer: Peer, range_key: str | None) -> dict[str, Any]:
    seconds = range_seconds(range_key)
    now = utcnow()
    start = now - timedelta(seconds=seconds)
    use_minute = seconds > 2 * 3600
    points: list[dict[str, Any]] = []
    if use_minute:
        rows = list(
            db.scalars(
                select(PeerSample1m)
                .where(PeerSample1m.peer_id == peer.id, PeerSample1m.ts >= start)
                .order_by(PeerSample1m.ts)
            )
        )
        for row in rows:
            points.append(_point(row.ts, row.rx_bps_avg, row.tx_bps_avg, row.online_ratio >= 0.5))
        granularity = "1m"
    else:
        rows = list(
            db.scalars(
                select(PeerSample)
                .where(PeerSample.peer_id == peer.id, PeerSample.ts >= start)
                .order_by(PeerSample.ts)
            )
        )
        for row in rows:
            points.append(_point(row.ts, row.rx_bps, row.tx_bps, row.online))
        granularity = "raw"
    return {
        "range": range_key or "1h",
        "granularity": granularity,
        "points": points,
    }


def router_sparklines(db: Session, router_id: str, range_key: str | None = "1h") -> dict[str, list[list[float]]]:
    seconds = range_seconds(range_key)
    start = utcnow() - timedelta(seconds=seconds)
    rows = db.execute(
        select(PeerSample.peer_id, PeerSample.ts, PeerSample.rx_bps, PeerSample.tx_bps)
        .join(Peer, Peer.id == PeerSample.peer_id)
        .where(Peer.router_id == router_id, PeerSample.ts >= start)
        .order_by(PeerSample.peer_id, PeerSample.ts)
    )
    result: dict[str, list[list[float]]] = defaultdict(list)
    for peer_id, ts, rx_bps, tx_bps in rows:
        result[peer_id].append([round(ensure_utc(ts).timestamp(), 1), round(float(rx_bps + tx_bps), 2)])
    return dict(result)


def router_overview(db: Session, router_id: str, range_key: str | None) -> dict[str, Any]:
    seconds = range_seconds(range_key)
    range_name = range_key or "1h"
    now = utcnow()
    start = now - timedelta(seconds=seconds)
    peers = list(
        db.scalars(select(Peer).where(Peer.router_id == router_id, Peer.desired_state != "revoked"))
    )

    bucket_seconds = 60 if seconds <= 3600 else 300
    buckets: dict[int, dict[str, float]] = defaultdict(lambda: {"rx": 0.0, "tx": 0.0, "online": 0.0, "n": 0.0})

    if seconds <= 3600:
        rows = db.execute(
            select(PeerSample.peer_id, PeerSample.ts, PeerSample.rx_bps, PeerSample.tx_bps, PeerSample.online)
            .join(Peer, Peer.id == PeerSample.peer_id)
            .where(Peer.router_id == router_id, Peer.desired_state != "revoked", PeerSample.ts >= start)
            .order_by(PeerSample.ts)
        )
        for _pid, ts, rx, tx, online in rows:
            key = int(ensure_utc(ts).timestamp() // bucket_seconds) * bucket_seconds
            b = buckets[key]
            b["rx"] += float(rx or 0)
            b["tx"] += float(tx or 0)
            b["online"] += 1.0 if online else 0.0
            b["n"] += 1.0
    else:
        rows = db.execute(
            select(PeerSample1m.peer_id, PeerSample1m.ts, PeerSample1m.rx_bps_avg, PeerSample1m.tx_bps_avg, PeerSample1m.online_ratio)
            .join(Peer, Peer.id == PeerSample1m.peer_id)
            .where(Peer.router_id == router_id, Peer.desired_state != "revoked", PeerSample1m.ts >= start)
            .order_by(PeerSample1m.ts)
        )
        for _pid, ts, rx, tx, online_ratio in rows:
            key = int(ensure_utc(ts).timestamp() // bucket_seconds) * bucket_seconds
            b = buckets[key]
            b["rx"] += float(rx or 0)
            b["tx"] += float(tx or 0)
            b["online"] += 1.0 if online_ratio >= 0.5 else 0.0
            b["n"] += 1.0

    # average per bucket across peers that reported in that bucket (approx via unique counts is complex;
    # instead report per-timestamp sums divided by number of online peers? Keep simple sums and average online count).
    series: list[dict[str, Any]] = []
    # Count distinct peers per bucket to normalize online count correctly.
    if seconds <= 3600:
        distinct_rows = db.execute(
            select(PeerSample.ts, PeerSample.peer_id)
            .join(Peer, Peer.id == PeerSample.peer_id)
            .where(Peer.router_id == router_id, Peer.desired_state != "revoked", PeerSample.ts >= start)
        )
    else:
        distinct_rows = db.execute(
            select(PeerSample1m.ts, PeerSample1m.peer_id)
            .join(Peer, Peer.id == PeerSample1m.peer_id)
            .where(Peer.router_id == router_id, Peer.desired_state != "revoked", PeerSample1m.ts >= start)
        )
    per_bucket_peers: dict[int, set[str]] = defaultdict(set)
    for ts, pid in distinct_rows:
        key = int(ensure_utc(ts).timestamp() // bucket_seconds) * bucket_seconds
        per_bucket_peers[key].add(pid)

    for key in sorted(buckets):
        b = buckets[key]
        denom = max(len(per_bucket_peers.get(key, set())) or 1, 1)
        # Sum of per-peer average rates in bucket => divide by number of distinct peers/observations per peer.
        # We have sum over samples; observations per peer ~ bucket_seconds / interval. Use n/denom.
        obs_per_peer = max(b["n"] / denom, 1.0)
        series.append(
            {
                "t": key,
                "ts": datetime.fromtimestamp(key, tz=start.tzinfo).isoformat(),
                "rx_bps": round(b["rx"] / obs_per_peer, 2),
                "tx_bps": round(b["tx"] / obs_per_peer, 2),
                "online": round(b["online"] / obs_per_peer, 1),
            }
        )

    online_now = sum(1 for p in peers if p.online and p.observed_state == "active")
    top = sorted(peers, key=lambda p: (p.total_rx_bytes or 0) + (p.total_tx_bytes or 0), reverse=True)[:5]
    return {
        "range": range_name,
        "online_now": online_now,
        "total_peers": len(peers),
        "total_rx_bytes": sum((p.total_rx_bytes or 0) for p in peers),
        "total_tx_bytes": sum((p.total_tx_bytes or 0) for p in peers),
        "series": series,
        "top_peers": [
            {
                "id": p.id,
                "name": p.name,
                "comment": p.comment,
                "owner": p.owner,
                "allowed_address": p.allowed_address,
                "online": p.online,
                "rx_bps": p.rx_bps,
                "tx_bps": p.tx_bps,
                "total_rx_bytes": p.total_rx_bytes,
                "total_tx_bytes": p.total_tx_bytes,
            }
            for p in top
        ],
    }
