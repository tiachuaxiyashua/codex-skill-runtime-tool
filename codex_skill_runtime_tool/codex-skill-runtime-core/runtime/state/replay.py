"""Deterministic reconstruction of observable runtime state."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping, Tuple

from .blobs import BlobStore
from .database import StateDatabase
from .repository import StateRepository


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class StateSnapshot:
    session_id: str
    session: Mapping[str, Any]
    events: Tuple[Mapping[str, Any], ...]
    artifacts: Tuple[Mapping[str, Any], ...]
    state_hash: str


class StateReplayer:
    """Replay state records without repeating external side effects."""

    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.repository = StateRepository(database)

    def snapshot(self, session_id: str) -> StateSnapshot:
        with self.database.transaction() as connection:
            session_row = connection.execute(
                "SELECT label,status,metadata_json,outcome_json FROM sessions WHERE id=?", (session_id,),
            ).fetchone()
            if session_row is None:
                raise KeyError(f"unknown session {session_id!r}")
            artifact_rows = connection.execute(
                """SELECT blob_digest,path,media_type,provenance_json
                   FROM artifacts WHERE session_id=?
                   ORDER BY path,blob_digest,media_type,provenance_json""",
                (session_id,),
            ).fetchall()
        session = {
            "label": str(session_row["label"]),
            "status": str(session_row["status"]),
            "metadata": json.loads(session_row["metadata_json"] or "{}"),
            "outcome": json.loads(session_row["outcome_json"]) if session_row["outcome_json"] else None,
        }
        events = tuple({
            "sequence": int(item["sequence"]),
            "idempotency_key": str(item["idempotency_key"]),
            "schema_version": str(item["schema_version"]),
            "type": str(item["type"]),
            "message": str(item["message"]),
            "payload": dict(item["payload"]),
        } for item in self.repository.list_events(session_id))
        artifacts = tuple({
            "blob_digest": str(item["blob_digest"] or ""),
            "path": str(item["path"] or ""),
            "media_type": str(item["media_type"] or ""),
            "provenance": json.loads(item["provenance_json"] or "{}"),
        } for item in artifact_rows)
        payload = {"session": session, "events": events, "artifacts": artifacts}
        digest = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
        return StateSnapshot(session_id, session, events, artifacts, digest)

    def replay(self, snapshot: StateSnapshot, *, target_session_id: str) -> StateSnapshot:
        if self.repository.get_session(target_session_id) is not None:
            raise ValueError(f"target session already exists: {target_session_id}")
        try:
            self.repository.upsert_session(
                target_session_id,
                label=str(snapshot.session["label"]),
                status=str(snapshot.session["status"]),
                metadata=dict(snapshot.session.get("metadata") or {}),
                outcome=snapshot.session.get("outcome"),
            )
            for event in snapshot.events:
                self.repository.append_event(
                    target_session_id,
                    str(event["type"]),
                    str(event["message"]),
                    dict(event.get("payload") or {}),
                    idempotency_key=str(event["idempotency_key"]),
                    schema_version=str(event.get("schema_version") or "runtime-event/v1"),
                )
            blobs = BlobStore(self.database.state_root, self.database)
            for index, artifact in enumerate(snapshot.artifacts, start=1):
                digest = str(artifact.get("blob_digest") or "")
                if digest:
                    blobs.get(digest)
                    blobs.add_reference(
                        f"replay:{target_session_id}:{index}",
                        target_session_id,
                        digest,
                        path=str(artifact.get("path") or ""),
                        media_type=str(artifact.get("media_type") or "") or None,
                        provenance=dict(artifact.get("provenance") or {}),
                    )
                else:
                    with self.database.transaction(write=True) as connection:
                        connection.execute(
                            "INSERT INTO artifacts VALUES(?,?,?,?,?,?,?)",
                            (
                                f"replay:{target_session_id}:{index}", target_session_id, None,
                                str(artifact.get("path") or ""),
                                str(artifact.get("media_type") or "") or None,
                                _canonical(dict(artifact.get("provenance") or {})), "replayed",
                            ),
                        )
            replayed = self.snapshot(target_session_id)
            if replayed.state_hash != snapshot.state_hash:
                raise RuntimeError(
                    f"replay hash mismatch: expected {snapshot.state_hash}, got {replayed.state_hash}"
                )
            return replayed
        except Exception:
            self._discard_partial_replay(target_session_id)
            raise

    def _discard_partial_replay(self, session_id: str) -> None:
        with self.database.transaction(write=True) as connection:
            references = connection.execute(
                """SELECT blob_digest,COUNT(*) AS refs FROM artifacts
                   WHERE session_id=? AND blob_digest IS NOT NULL GROUP BY blob_digest""",
                (session_id,),
            ).fetchall()
            for item in references:
                connection.execute(
                    "UPDATE blobs SET ref_count=MAX(0,ref_count-?) WHERE digest=?",
                    (int(item["refs"]), str(item["blob_digest"])),
                )
            connection.execute("DELETE FROM sessions WHERE id=?", (session_id,))
