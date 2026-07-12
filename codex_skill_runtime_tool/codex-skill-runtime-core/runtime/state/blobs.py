"""Atomic content-addressed blob storage."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .database import StateDatabase


class BlobIntegrityError(IOError):
    pass


@dataclass(frozen=True)
class BlobRecord:
    digest: str
    size_bytes: int
    media_type: str
    path: Path


class BlobStore:
    def __init__(self, state_root: Path, database: StateDatabase) -> None:
        self.root = Path(state_root).resolve() / "blobs" / "sha256"
        self.database = database
        self.database.initialize()
        self._lock = threading.Lock()

    def put(self, content: bytes, *, media_type: str = "application/octet-stream") -> BlobRecord:
        digest = hashlib.sha256(content).hexdigest()
        path = self.root / digest[:2] / digest
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                self._verify(path, digest, len(content))
            else:
                descriptor, raw_temp = tempfile.mkstemp(prefix=f".{digest}.", dir=path.parent)
                temporary = Path(raw_temp)
                try:
                    with os.fdopen(descriptor, "wb") as handle:
                        handle.write(content)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temporary, path)
                finally:
                    temporary.unlink(missing_ok=True)
            with self.database.transaction(write=True) as connection:
                connection.execute(
                    """INSERT INTO blobs(digest,size_bytes,media_type,path,ref_count,created_at)
                       VALUES(?,?,?,?,0,?) ON CONFLICT(digest) DO UPDATE SET
                       size_bytes=excluded.size_bytes,media_type=excluded.media_type,path=excluded.path""",
                    (digest, len(content), media_type, str(path), _now()),
                )
        return BlobRecord(digest, len(content), media_type, path)

    def get(self, digest: str) -> bytes:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM blobs WHERE digest=?", (digest,)).fetchone()
        if row is None:
            raise KeyError(digest)
        path = Path(row["path"])
        self._verify(path, digest, int(row["size_bytes"]))
        return path.read_bytes()

    def add_reference(
        self,
        artifact_id: str,
        session_id: str,
        digest: str,
        *,
        provenance=None,
        path: str = "",
        media_type: str = "application/octet-stream",
    ) -> None:
        with self.database.transaction(write=True) as connection:
            blob = connection.execute("SELECT * FROM blobs WHERE digest=?", (digest,)).fetchone()
            if blob is None:
                raise KeyError(digest)
            existing = connection.execute("SELECT blob_digest FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
            if existing is not None:
                if existing["blob_digest"] != digest:
                    raise BlobIntegrityError(f"artifact {artifact_id!r} already references another blob")
                return
            connection.execute(
                """INSERT INTO artifacts(id,session_id,blob_digest,path,media_type,provenance_json,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (artifact_id, session_id, digest, path, media_type,
                 json.dumps(provenance or {}, ensure_ascii=False, sort_keys=True), _now()),
            )
            connection.execute("UPDATE blobs SET ref_count=ref_count+1 WHERE digest=?", (digest,))

    @staticmethod
    def _verify(path: Path, digest: str, size: int) -> None:
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise BlobIntegrityError(f"blob {digest} is missing: {exc}") from exc
        actual = hashlib.sha256(content).hexdigest()
        if len(content) != size or actual != digest:
            raise BlobIntegrityError(f"blob {digest} failed integrity check")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
