from __future__ import annotations

import fcntl
import hashlib
import os
import tempfile
import threading
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import text
from sqlalchemy.orm import Session

_local_locks: dict[str, threading.RLock] = {}
_local_locks_guard = threading.Lock()


def _local_lock(router_id: str) -> threading.RLock:
    with _local_locks_guard:
        lock = _local_locks.get(router_id)
        if lock is None:
            lock = threading.RLock()
            _local_locks[router_id] = lock
        return lock


def _advisory_key(router_id: str) -> int:
    digest = hashlib.sha256(router_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def _lock_file_path(router_id: str) -> str:
    digest = hashlib.sha256(router_id.encode("utf-8")).hexdigest()[:24]
    return os.path.join(tempfile.gettempdir(), f"wgctl-lock-{digest}.lock")


@contextmanager
def router_lock(db: Session, router_id: str) -> Iterator[None]:
    """Serialize operations for a key across threads and processes.

    - PostgreSQL: session-level advisory lock (survives intermediate commits).
    - SQLite / other: in-process RLock + advisory file lock (cross-process on the same host).
    """
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    if dialect == "postgresql":
        key = _advisory_key(router_id)
        db.execute(text("SELECT pg_advisory_lock(:key)"), {"key": key})
        # Commit the lock-acquisition statement so the body starts with a clean transaction.
        db.commit()
        failed = False
        try:
            yield
        except BaseException:
            failed = True
            try:
                db.rollback()
            except Exception:
                pass
            raise
        finally:
            if not failed:
                try:
                    if db.in_transaction():
                        db.commit()
                except Exception:
                    try:
                        db.rollback()
                    except Exception:
                        pass
            unlocked = False
            for _attempt in range(2):
                try:
                    db.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                    db.commit()
                    unlocked = True
                    break
                except Exception:
                    try:
                        db.rollback()
                    except Exception:
                        pass
            if not unlocked:  # pragma: no cover - last resort; connection close releases the lock
                try:
                    db.close()
                except Exception:
                    pass
    else:
        lock = _local_lock(router_id)
        lock.acquire()
        lock_file = None
        try:
            lock_file = open(_lock_file_path(router_id), "a+")
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            if lock_file is not None:
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                finally:
                    lock_file.close()
            lock.release()


@contextmanager
def stats_lock(db: Session) -> Iterator[None]:
    """Global lock coordinating stats rollup and clearing across API and worker."""
    with router_lock(db, "__stats_global__"):
        yield
