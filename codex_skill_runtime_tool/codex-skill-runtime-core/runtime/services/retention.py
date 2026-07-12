from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Tuple


PROTECTED_STATUSES = {"created", "running", "waiting_user", "queued", "answered"}


@dataclass(frozen=True)
class RetentionResult:
    session_ids: Tuple[str, ...]
    blob_digests: Tuple[str, ...]
    reclaimed_bytes: int
    dry_run: bool


class RetentionService:
    def __init__(self, state_root: Path, database) -> None:
        self.state_root = Path(state_root).resolve()
        self.database = database
        self.database.initialize()

    def apply(self, *, older_than_days: int, dry_run: bool = True) -> RetentionResult:
        if older_than_days < 0:
            raise ValueError("older_than_days cannot be negative")
        cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat(timespec="seconds")
        with self.database.transaction(write=not dry_run) as connection:
            rows = connection.execute(
                "SELECT id FROM sessions WHERE updated_at<? ORDER BY id", (cutoff,),
            ).fetchall()
            session_ids = tuple(row["id"] for row in rows if self._eligible(connection, row["id"]))
            if not session_ids:
                return RetentionResult((), (), 0, dry_run)
            placeholders = ",".join("?" for _ in session_ids)
            blob_rows = connection.execute(
                f"SELECT blob_digest,COUNT(*) AS refs FROM artifacts WHERE session_id IN ({placeholders}) "
                "AND blob_digest IS NOT NULL GROUP BY blob_digest", session_ids,
            ).fetchall()
            candidates = tuple((row["blob_digest"], int(row["refs"])) for row in blob_rows)
            if dry_run:
                reclaimed = self._reclaimable_bytes(connection, candidates)
                digests = tuple(digest for digest, _ in candidates)
                return RetentionResult(session_ids, digests, reclaimed, True)
            for digest, refs in candidates:
                connection.execute(
                    "UPDATE blobs SET ref_count=MAX(0,ref_count-?) WHERE digest=?", (refs, digest),
                )
            connection.execute(f"DELETE FROM sessions WHERE id IN ({placeholders})", session_ids)
            zero_rows = connection.execute(
                "SELECT digest,path,size_bytes FROM blobs WHERE ref_count=0",
            ).fetchall()
        reclaimed = 0
        removed = []
        for row in zero_rows:
            path = Path(row["path"])
            try:
                path.unlink(missing_ok=True)
            except TypeError:  # Python 3.7 compatibility for downstream users.
                if path.exists():
                    path.unlink()
            reclaimed += int(row["size_bytes"])
            removed.append(row["digest"])
        if removed:
            placeholders = ",".join("?" for _ in removed)
            with self.database.transaction(write=True) as connection:
                connection.execute(f"DELETE FROM blobs WHERE digest IN ({placeholders}) AND ref_count=0", removed)
        return RetentionResult(session_ids, tuple(removed), reclaimed, False)

    @staticmethod
    def _eligible(connection, session_id: str) -> bool:
        row = connection.execute("SELECT status FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None or str(row["status"]).lower() in PROTECTED_STATUSES:
            return False
        active_bridge = connection.execute(
            "SELECT 1 FROM runtime_bridge_sessions_v5 WHERE native_id=? "
            "AND status NOT IN ('SUCCESS','FAILED','CANCELLED')", (session_id,),
        ).fetchone()
        return active_bridge is None

    @staticmethod
    def _reclaimable_bytes(connection, candidates) -> int:
        total = 0
        for digest, refs in candidates:
            row = connection.execute("SELECT ref_count,size_bytes FROM blobs WHERE digest=?", (digest,)).fetchone()
            if row and int(row["ref_count"]) <= refs:
                total += int(row["size_bytes"])
        return total
