"""Transactional repositories for runtime state."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .database import StateDatabase


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StateRepository:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()

    def upsert_session(
        self,
        session_id: str,
        *,
        label: str,
        status: str,
        metadata: Optional[Mapping[str, Any]] = None,
        outcome: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                """INSERT INTO sessions(id,label,status,metadata_json,outcome_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET label=excluded.label,
                   status=excluded.status,metadata_json=excluded.metadata_json,
                   outcome_json=COALESCE(excluded.outcome_json,sessions.outcome_json),updated_at=excluded.updated_at""",
                (session_id, label, status, _json(metadata or {}), _json(outcome) if outcome is not None else None, now, now),
            )
            row = connection.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        value = dict(row)
        value["metadata"] = json.loads(value.pop("metadata_json"))
        value["outcome"] = json.loads(value.pop("outcome_json")) if value.get("outcome_json") else None
        return value

    def append_event(
        self,
        session_id: str,
        type_: str,
        message: str,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str,
        schema_version: str = "runtime-event/v1",
    ) -> Dict[str, Any]:
        if not idempotency_key:
            raise ValueError("idempotency_key is required")
        with self.database.transaction(write=True) as connection:
            existing = connection.execute(
                "SELECT * FROM events WHERE session_id=? AND idempotency_key=?",
                (session_id, idempotency_key),
            ).fetchone()
            if existing is None:
                sequence = int(connection.execute(
                    "SELECT COALESCE(MAX(sequence),0)+1 FROM events WHERE session_id=?", (session_id,)
                ).fetchone()[0])
                connection.execute(
                    "INSERT INTO events(session_id,sequence,idempotency_key,type,message,payload_json,created_at,schema_version) VALUES(?,?,?,?,?,?,?,?)",
                    (session_id, sequence, idempotency_key, type_, message, _json(payload), _now(), schema_version),
                )
                existing = connection.execute(
                    "SELECT * FROM events WHERE session_id=? AND idempotency_key=?",
                    (session_id, idempotency_key),
                ).fetchone()
        return _event_row(existing)

    def list_events(self, session_id: str) -> List[Dict[str, Any]]:
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM events WHERE session_id=? ORDER BY sequence", (session_id,)
            ).fetchall()
        return [_event_row(row) for row in rows]

    def upsert_workflow(self, workflow_id: str, session_id: str, status: str, state: Mapping[str, Any]) -> None:
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                """INSERT INTO workflows(id,session_id,status,state_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,
                   state_json=excluded.state_json,updated_at=excluded.updated_at""",
                (workflow_id, session_id, status, _json(state), now, now),
            )

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        return _session_row(row) if row else None

    def commit_session_outcome(self, session_id: str, outcome: Mapping[str, Any]) -> Dict[str, Any]:
        """Commit the session terminal outcome once and return the winning session row."""
        with self.database.transaction(write=True) as connection:
            updated = connection.execute(
                "UPDATE sessions SET outcome_json=?,updated_at=? WHERE id=? AND outcome_json IS NULL",
                (_json(outcome), _now(), session_id),
            ).rowcount
            row = connection.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            raise KeyError(session_id)
        value = _session_row(row)
        if updated == 0 and value["outcome"] != dict(outcome):
            raise RuntimeError(f"session {session_id} already has a different terminal outcome")
        return value

    def list_sessions(self) -> List[Dict[str, Any]]:
        with self.database.transaction() as connection:
            rows = connection.execute("SELECT * FROM sessions ORDER BY created_at,id").fetchall()
        result = []
        for row in rows:
            result.append(_session_row(row))
        return result

    def upsert_job(self, job: Mapping[str, Any]) -> Dict[str, Any]:
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                """INSERT INTO jobs(id,operation,status,command_json,cwd,pid,started_at,updated_at,finished_at,returncode,stdout,stderr,metadata_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET operation=excluded.operation,status=excluded.status,
                   command_json=excluded.command_json,cwd=excluded.cwd,pid=excluded.pid,updated_at=excluded.updated_at,
                   finished_at=excluded.finished_at,returncode=excluded.returncode,stdout=excluded.stdout,
                   stderr=excluded.stderr,metadata_json=excluded.metadata_json""",
                (str(job["id"]), str(job.get("operation", "")), str(job.get("status", "unknown")),
                 _json(job.get("command", [])), str(job.get("cwd", "")), job.get("pid"),
                 job.get("started_at") or now, job.get("updated_at") or now, job.get("finished_at"),
                 job.get("returncode"), str(job.get("stdout", "")), str(job.get("stderr", "")),
                 _json(job.get("metadata", {}))),
            )
        return self.get_job(str(job["id"]))

    def update_job(self, job_id: str, **updates: Any) -> Optional[Dict[str, Any]]:
        current = self.get_job(job_id)
        if current is None:
            return None
        current.update({key: value for key, value in updates.items() if value is not None})
        current["updated_at"] = _now()
        return self.upsert_job(current)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return _job_row(row) if row else None

    def list_jobs(self, *, limit: int = 1000) -> List[Dict[str, Any]]:
        with self.database.transaction() as connection:
            rows = connection.execute("SELECT * FROM jobs ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
        return [_job_row(row) for row in rows]

    def delete_jobs(self, ids: Iterable[str]) -> int:
        values = tuple(dict.fromkeys(str(item) for item in ids))
        if not values:
            return 0
        with self.database.transaction(write=True) as connection:
            before = connection.total_changes
            connection.executemany("DELETE FROM jobs WHERE id=?", ((item,) for item in values))
            return connection.total_changes - before

    def get_import(self, source_path: str, content_hash: str):
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM legacy_imports WHERE source_path=? AND content_hash=?",
                (source_path, content_hash),
            ).fetchone()
        return dict(row) if row else None

    def record_import(self, source_path: str, content_hash: str, backup_path: str, count: int) -> None:
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO legacy_imports VALUES(?,?,?,?,?)",
                (source_path, content_hash, backup_path, count, _now()),
            )

    def list_imports(self):
        with self.database.transaction() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM legacy_imports ORDER BY imported_at")]


def _job_row(row) -> Dict[str, Any]:
    value = dict(row)
    value["command"] = json.loads(value.pop("command_json"))
    value["metadata"] = json.loads(value.pop("metadata_json"))
    return value


def _session_row(row) -> Dict[str, Any]:
    value = dict(row)
    value["metadata"] = json.loads(value.pop("metadata_json"))
    raw_outcome = value.pop("outcome_json")
    value["outcome"] = json.loads(raw_outcome) if raw_outcome else None
    return value


def _event_row(row) -> Dict[str, Any]:
    value = dict(row)
    value["payload"] = json.loads(value.pop("payload_json"))
    return value
