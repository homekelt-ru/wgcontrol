from __future__ import annotations

import logging
import time

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.timeutil import ensure_utc, utcnow
from app.models.entities import Router
from app.services.routeros import RouterOSError
from app.services.stats import rollup_and_cleanup
from app.services.sync import cleanup_pending_credentials, poll_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("wgctl.worker")


def run_forever() -> None:
    settings = get_settings()
    logger.info("Worker started (tick=%ss)", settings.poller_tick_seconds)
    failures: dict[str, dict] = {}
    last_rollup = 0.0
    while True:
        loop_start = time.monotonic()
        try:
            with SessionLocal() as db:
                routers = list(db.scalars(select(Router).where(Router.enabled.is_(True))))
                mono = time.monotonic()
                for router in routers:
                    state = failures.get(router.id, {})
                    if mono < state.get("next", 0.0):
                        continue
                    last_sync = ensure_utc(router.last_sync_at)
                    if last_sync is not None:
                        elapsed = (utcnow() - last_sync).total_seconds()
                        if elapsed < max(router.poll_interval_s, 5) - 1:
                            continue
                    try:
                        summary = poll_router(db, router)
                        failures.pop(router.id, None)
                        if summary and (summary.get("imported") or summary.get("recreated") or summary.get("removed")):
                            logger.info(
                                "Router %s: imported=%s recreated=%s removed=%s",
                                router.name,
                                summary.get("imported"),
                                summary.get("recreated"),
                                summary.get("removed"),
                            )
                        if summary and summary.get("errors"):
                            logger.warning("Router %s partial errors: %s", router.name, "; ".join(summary["errors"]))
                    except RouterOSError as exc:
                        fails = state.get("fails", 0) + 1
                        delay = min(300, max(router.poll_interval_s, 5) * (2 ** min(fails, 4)))
                        failures[router.id] = {"fails": fails, "next": time.monotonic() + delay}
                        logger.warning("Router %s poll failed: %s (retry in %ss)", router.name, exc, delay)
                    except Exception as exc:  # keep worker alive on unexpected errors
                        db.rollback()
                        fails = state.get("fails", 0) + 1
                        delay = min(300, max(router.poll_interval_s, 5) * (2 ** min(fails, 4)))
                        failures[router.id] = {"fails": fails, "next": time.monotonic() + delay}
                        logger.exception("Router %s unexpected poll error: %s", router.name, exc)

                if time.monotonic() - last_rollup >= 30:
                    try:
                        rollup_and_cleanup(db)
                        cleanup_pending_credentials(db)
                        db.commit()
                    except Exception as exc:
                        db.rollback()
                        logger.exception("Stats rollup failed: %s", exc)
                    last_rollup = time.monotonic()
        except Exception as exc:  # database temporarily unavailable
            logger.exception("Worker loop error: %s", exc)
        elapsed = time.monotonic() - loop_start
        sleep_for = max(0.5, settings.poller_tick_seconds - elapsed)
        time.sleep(sleep_for)


if __name__ == "__main__":
    try:
        run_forever()
    except KeyboardInterrupt:
        pass
