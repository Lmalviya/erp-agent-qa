"""SQLite persistence with instant baseline snapshot / restore.

Reset strategy (ADR-001): on first boot each service builds its schema, loads
seed rows, and copies the result to ``snapshots/<svc>.baseline.sqlite3`` with
the SQLite online-backup API. ``restore_baseline`` copies the snapshot back
over the live DB page-by-page; for these databases that takes ~1 ms, it resets
AUTOINCREMENT counters (sqlite_sequence lives in the file), so generated ids
are identical on every run — a prerequisite for deterministic golden asserts.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from mock_erp.seed.data import SCHEMAS, SEED_ROWS

_RESET_LOCK = threading.RLock()


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


class ServiceDB:
    def __init__(self, service: str, db_path: Path, snapshot_path: Path):
        self.service = service
        self.db_path = db_path
        self.snapshot_path = snapshot_path

    # ---- lifecycle -------------------------------------------------------
    def build_baseline(self, force: bool = False) -> None:
        """Create schema + seed into the snapshot file (idempotent)."""
        if self.snapshot_path.exists() and not force:
            return
        self.snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.snapshot_path.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        conn = _connect(tmp)
        try:
            conn.executescript(SCHEMAS[self.service])
            for table, rows in SEED_ROWS.get(self.service, {}).items():
                for row in rows:
                    cols = ", ".join(row)
                    qs = ", ".join("?" for _ in row)
                    conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({qs})", tuple(row.values()))
        finally:
            conn.close()
        tmp.replace(self.snapshot_path)

    def restore_baseline(self) -> None:
        self.restore_from(self.snapshot_path)

    def restore_from(self, source: Path) -> None:
        with _RESET_LOCK:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            src = _connect(source)
            dst = _connect(self.db_path)
            try:
                src.backup(dst)
            finally:
                src.close()
                dst.close()

    def snapshot_to(self, target: Path) -> None:
        with _RESET_LOCK:
            target.parent.mkdir(parents=True, exist_ok=True)
            src = _connect(self.db_path)
            dst = _connect(target)
            try:
                src.backup(dst)
            finally:
                src.close()
                dst.close()

    # ---- access ----------------------------------------------------------
    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """A single IMMEDIATE transaction; commits on success, rolls back on error."""
        with _RESET_LOCK:
            conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        conn = _connect(self.db_path)
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()
