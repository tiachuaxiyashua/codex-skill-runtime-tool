"""Fenced job claim, mutation, and expired-worker recovery."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Callable, Iterable, List, Optional

from .leases import Lease, LeaseConflict
from .repository import StateRepository


class JobLeaseCoordinator:
    def __init__(self, repository: StateRepository, *, clock: Callable[[], float] = time.time) -> None:
        self.repository = repository
        self.database = repository.database
        self.clock = clock

    def claim(self, job_id: str, owner: str, *, ttl_seconds: float) -> Lease:
        now = self.clock()
        resource = f"job:{job_id}"
        with self.database.transaction(write=True) as connection:
            job = connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                raise KeyError(job_id)
            current = connection.execute("SELECT * FROM leases WHERE resource=?", (resource,)).fetchone()
            if current is not None and float(current["expires_at"]) > now:
                raise LeaseConflict(f"job {job_id!r} is claimed by {current['owner']!r}")
            token = int(current["fencing_token"]) + 1 if current is not None else 1
            metadata = json.loads(job["metadata_json"])
            metadata["lease"] = {"owner": owner, "fencing_token": token}
            connection.execute(
                """INSERT INTO leases(resource,owner,fencing_token,expires_at,heartbeat_at,metadata_json)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(resource) DO UPDATE SET owner=excluded.owner,
                   fencing_token=excluded.fencing_token,expires_at=excluded.expires_at,
                   heartbeat_at=excluded.heartbeat_at,metadata_json=excluded.metadata_json""",
                (resource, owner, token, now + ttl_seconds, now, "{}"),
            )
            connection.execute(
                "UPDATE jobs SET status='running', metadata_json=?, updated_at=? WHERE id=?",
                (json.dumps(metadata, sort_keys=True), _now(), job_id),
            )
        return Lease(resource, owner, token, now + ttl_seconds, now, {})

    def update(self, job_id: str, owner: str, fencing_token: int, **updates):
        now = self.clock()
        with self.database.transaction(write=True) as connection:
            lease = connection.execute(
                "SELECT 1 FROM leases WHERE resource=? AND owner=? AND fencing_token=? AND expires_at>?",
                (f"job:{job_id}", owner, fencing_token, now),
            ).fetchone()
            if lease is None:
                raise LeaseConflict(f"stale job update for {job_id!r}")
            job = connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                raise KeyError(job_id)
            status = str(updates.get("status", job["status"]))
            returncode = updates.get("returncode", job["returncode"])
            finished_at = updates.get("finished_at", job["finished_at"])
            metadata = json.loads(job["metadata_json"])
            if updates.get("metadata") is not None:
                metadata.update(dict(updates["metadata"]))
            connection.execute(
                "UPDATE jobs SET status=?,returncode=?,finished_at=?,metadata_json=?,updated_at=? WHERE id=?",
                (status, returncode, finished_at, json.dumps(metadata, sort_keys=True), _now(), job_id),
            )
        return self.repository.get_job(job_id)

    def recover_expired(self, *, retryable_operations: Iterable[str]) -> List[str]:
        retryable = set(retryable_operations)
        now = self.clock()
        recovered: List[str] = []
        with self.database.transaction(write=True) as connection:
            rows = connection.execute(
                """SELECT jobs.*, leases.expires_at FROM jobs
                   LEFT JOIN leases ON leases.resource=('job:' || jobs.id)
                   WHERE jobs.status IN ('starting','running','cancel_requested')
                   AND (leases.resource IS NULL OR leases.expires_at<=?)""",
                (now,),
            ).fetchall()
            for row in rows:
                can_retry = str(row["operation"]) in retryable
                metadata = json.loads(row["metadata_json"])
                metadata["recovery"] = {"reason": "lease_expired", "retryable": can_retry, "recovered_at": _now()}
                connection.execute(
                    "UPDATE jobs SET status=?,finished_at=?,metadata_json=?,updated_at=? WHERE id=?",
                    ("queued" if can_retry else "failed", None if can_retry else _now(),
                     json.dumps(metadata, sort_keys=True), _now(), row["id"]),
                )
                recovered.append(str(row["id"]))
        return recovered


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
