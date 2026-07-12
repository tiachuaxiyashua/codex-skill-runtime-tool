"""Transactional leases with fencing tokens."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Callable, Mapping

from .database import StateDatabase


class LeaseConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Lease:
    resource: str
    owner: str
    fencing_token: int
    expires_at: float
    heartbeat_at: float
    metadata: Mapping[str, object]


class LeaseManager:
    def __init__(self, database: StateDatabase, *, clock: Callable[[], float] = time.time) -> None:
        self.database = database
        self.clock = clock
        self.database.initialize()

    def claim(self, resource: str, owner: str, *, ttl_seconds: float, metadata=None) -> Lease:
        if not resource or not owner or ttl_seconds <= 0:
            raise ValueError("resource, owner, and positive ttl_seconds are required")
        now = self.clock()
        with self.database.transaction(write=True) as connection:
            row = connection.execute("SELECT * FROM leases WHERE resource=?", (resource,)).fetchone()
            if row is not None and float(row["expires_at"]) > now:
                raise LeaseConflict(f"lease {resource!r} is owned by {row['owner']!r}")
            token = int(row["fencing_token"]) + 1 if row is not None else 1
            connection.execute(
                """INSERT INTO leases(resource,owner,fencing_token,expires_at,heartbeat_at,metadata_json)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(resource) DO UPDATE SET owner=excluded.owner,
                   fencing_token=excluded.fencing_token,expires_at=excluded.expires_at,
                   heartbeat_at=excluded.heartbeat_at,metadata_json=excluded.metadata_json""",
                (resource, owner, token, now + ttl_seconds, now, json.dumps(metadata or {}, sort_keys=True)),
            )
        return self.get(resource)

    def heartbeat(self, resource: str, owner: str, fencing_token: int, *, ttl_seconds: float) -> Lease:
        now = self.clock()
        with self.database.transaction(write=True) as connection:
            cursor = connection.execute(
                """UPDATE leases SET heartbeat_at=?, expires_at=?
                   WHERE resource=? AND owner=? AND fencing_token=? AND expires_at>?""",
                (now, now + ttl_seconds, resource, owner, fencing_token, now),
            )
            if cursor.rowcount != 1:
                raise LeaseConflict(f"stale lease heartbeat for {resource!r}")
        return self.get(resource)

    def release(self, resource: str, owner: str, fencing_token: int) -> None:
        with self.database.transaction(write=True) as connection:
            cursor = connection.execute(
                "DELETE FROM leases WHERE resource=? AND owner=? AND fencing_token=?",
                (resource, owner, fencing_token),
            )
            if cursor.rowcount != 1:
                raise LeaseConflict(f"stale lease release for {resource!r}")

    def get(self, resource: str) -> Lease:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM leases WHERE resource=?", (resource,)).fetchone()
        if row is None:
            raise KeyError(resource)
        return Lease(
            resource=str(row["resource"]), owner=str(row["owner"]),
            fencing_token=int(row["fencing_token"]), expires_at=float(row["expires_at"]),
            heartbeat_at=float(row["heartbeat_at"]), metadata=json.loads(row["metadata_json"]),
        )
