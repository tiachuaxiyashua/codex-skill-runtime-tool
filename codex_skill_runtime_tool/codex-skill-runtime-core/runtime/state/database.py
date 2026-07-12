"""Connection and migration boundary for runtime SQLite state."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Set

from .migrations import MIGRATION_1, MIGRATIONS, SCHEMA_VERSION


class StateDatabase:
    def __init__(self, state_root: Path, *, timeout_seconds: float = 30.0) -> None:
        self.state_root = Path(state_root).expanduser().resolve()
        self.path = self.state_root / "runtime.db"
        self.timeout_seconds = timeout_seconds
        self._initialization_lock = threading.RLock()
        self._initialized = False

    def connect(self) -> sqlite3.Connection:
        self.state_root.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=self.timeout_seconds, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(f"PRAGMA busy_timeout={int(self.timeout_seconds * 1000)}")
        connection.execute("PRAGMA synchronous=NORMAL")
        _enable_wal(connection, timeout_seconds=self.timeout_seconds)
        return connection

    def initialize(self) -> None:
        if self._initialized:
            return
        with self._initialization_lock:
            if self._initialized:
                return
            with self.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    # Keep MIGRATION_1 as the injectable v1 boundary used by rollback tests.
                    for statement in MIGRATION_1.split(";"):
                        statement = statement.strip()
                        if statement:
                            connection.execute(statement)
                    current = connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
                    if current > SCHEMA_VERSION:
                        raise RuntimeError(f"database schema {current} is newer than supported {SCHEMA_VERSION}")
                    if current < 1:
                        connection.execute(
                            "INSERT INTO schema_migrations(version, applied_at) VALUES(?, ?)",
                            (1, _now()),
                        )
                        current = 1
                    for version in range(current + 1, SCHEMA_VERSION + 1):
                        for statement in MIGRATIONS[version].split(";"):
                            statement = statement.strip()
                            if statement:
                                connection.execute(statement)
                        connection.execute(
                            "INSERT INTO schema_migrations(version, applied_at) VALUES(?, ?)",
                            (version, _now()),
                        )
                    connection.commit()
                    self._initialized = True
                except Exception:
                    connection.rollback()
                    raise

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        self.initialize()
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def schema_version(self) -> int:
        self.initialize()
        with self.connect() as connection:
            return int(connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0])

    def pragma(self, name: str) -> str:
        if not name.replace("_", "").isalnum():
            raise ValueError("invalid pragma name")
        with self.connect() as connection:
            return str(connection.execute(f"PRAGMA {name}").fetchone()[0])

    def tables(self) -> Set[str]:
        self.initialize()
        with self.connect() as connection:
            return {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def integrity_check(self) -> str:
        with self.connect() as connection:
            return str(connection.execute("PRAGMA integrity_check").fetchone()[0])

    def foreign_key_violations(self):
        with self.connect() as connection:
            return list(connection.execute("PRAGMA foreign_key_check"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _enable_wal(connection: sqlite3.Connection, *, timeout_seconds: float) -> None:
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    delay = 0.005
    while True:
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            if not any(marker in str(exc).lower() for marker in ("locked", "busy")):
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 0.1)
