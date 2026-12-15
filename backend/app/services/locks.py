from __future__ import annotations

import fcntl
import hashlib
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import text
from sqlalchemy.orm import Session

_local_locks: dict[str, threading.RLock] = {}
_local_locks_guard = threading.Lock()


class RouterLockTimeout(TimeoutError):
    """Raised when a router lock could not be acquired within the timeout."""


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
def router_lock(db: Session, router_id: str, timeout_s: float = 30.0) -> Iterator[None]:
    """Serialize operations for a key across threads and processes.

    - PostgreSQL: session-level advisory lock held on a dedicated connection for the
      whole critical section. Using a separate connection is important: the Session
      releases its own connection back to the pool on every commit, so an advisory
      lock acquired on it could stay attached to an idle pooled connection and never
      be released by unlock on another connection (deadlocking all later operations).
    - SQLite / other: in-process RLock + advisory file lock (cross-process on same host).
    """
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    if dialect == "postgresql":
        key = _advisory_key(router_id)
        bind = db.get_bind()
        from sqlalchemy.engine import Engine

        engine = bind if isinstance(bind, Engine) else bind.engine
        lock_conn = engine.connect()
        acquired = False
        try:
            deadline = time.monotonic() + timeout_s
            while True:
                result = lock_conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}).scalar()
                lock_conn.commit()
                if result:
                    acquired = True
                    break
                if time.monotonic() >= deadline:
                    raise RouterLockTimeout(
                        "Роутер занят другой операцией (ожидание блокировки истекло). Попробуйте ещё раз."
                    )
                time.sleep(0.1)
            yield
        finally:
            if acquired:
                try:
                    lock_conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                    lock_conn.commit()
                except Exception:
                    try:
                        lock_conn.rollback()
                    except Exception:
                        pass
            try:
                lock_conn.close()
            except Exception:
                pass
    else:
        lock = _local_lock(router_id)
        if not lock.acquire(timeout=timeout_s):
            raise RouterLockTimeout(
                "Роутер занят другой операцией (ожидание блокировки истекло). Попробуйте ещё раз."
            )
        lock_file = None
        acquired_file = False
        try:
            lock_file = open(_lock_file_path(router_id), "a+")
            deadline = time.monotonic() + timeout_s
            while True:
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired_file = True
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise RouterLockTimeout(
                            "Роутер занят другой операцией (ожидание блокировки истекло). Попробуйте ещё раз."
                        )
                    time.sleep(0.1)
            yield
        finally:
            if lock_file is not None:
                try:
                    if acquired_file:
                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                finally:
                    lock_file.close()
            lock.release()


@contextmanager
def stats_lock(db: Session) -> Iterator[None]:
    """Global lock coordinating stats rollup and clearing across API and worker."""
    with router_lock(db, "__stats_global__", timeout_s=30.0):
        yield
