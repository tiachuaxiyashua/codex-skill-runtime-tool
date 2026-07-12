"""Transactional single-terminal storage for execution outcomes."""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import fields
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Tuple

from runtime.state.database import StateDatabase

from .model import ExecutionOutcome, OutcomeStatus, ToolObservation
from .reducer import outcome_from_exception
from .surfaces import serialize_outcome


class OutcomeClaimTimeout(TimeoutError):
    pass


class OutcomeRepository:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()

    def claim(self, session_id: str, layer: str, idempotency_key: str) -> Tuple[str, Optional[ExecutionOutcome]]:
        if not session_id or not layer or not idempotency_key:
            raise ValueError("session_id, layer and idempotency_key are required")
        owner = f"{os.getpid()}:{uuid.uuid4().hex}"
        now = _now()
        with self.database.transaction(write=True) as connection:
            row = connection.execute(
                "SELECT * FROM execution_outcomes_v13 WHERE session_id=? AND layer=? AND idempotency_key=?",
                (session_id, layer, idempotency_key),
            ).fetchone()
            if row is None:
                connection.execute(
                    "INSERT INTO execution_outcomes_v13(session_id,layer,idempotency_key,status,outcome_json,owner,owner_pid,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (session_id, layer, idempotency_key, "RUNNING", None, owner, os.getpid(), now, now),
                )
                return owner, None
            if row["outcome_json"]:
                return "", deserialize_outcome(json.loads(row["outcome_json"]))
            owner_pid = row["owner_pid"]
            if owner_pid and not _process_exists(int(owner_pid)):
                outcome = outcome_from_exception(
                    RuntimeError(f"execution owner process {owner_pid} exited before terminal commit"),
                    message="Execution owner exited before terminal commit",
                )
                connection.execute(
                    "UPDATE execution_outcomes_v13 SET status=?,outcome_json=?,owner=NULL,owner_pid=NULL,updated_at=? "
                    "WHERE id=? AND status='RUNNING'",
                    (outcome.status.value, _json(serialize_outcome(outcome)), now, row["id"]),
                )
                return "", outcome
        return "", None

    def wait(self, session_id: str, layer: str, idempotency_key: str, *, timeout_seconds: float) -> ExecutionOutcome:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            outcome = self.get(session_id, layer, idempotency_key)
            if outcome is not None:
                return outcome
            time.sleep(0.01)
        raise OutcomeClaimTimeout(f"execution claim did not close within {timeout_seconds:g}s")

    def commit(self, session_id: str, layer: str, idempotency_key: str,
               owner: str, outcome: ExecutionOutcome) -> ExecutionOutcome:
        if not outcome.status.terminal:
            raise ValueError("only terminal outcomes can be committed")
        with self.database.transaction(write=True) as connection:
            updated = connection.execute(
                "UPDATE execution_outcomes_v13 SET status=?,outcome_json=?,owner=NULL,owner_pid=NULL,updated_at=? "
                "WHERE session_id=? AND layer=? AND idempotency_key=? AND status='RUNNING' AND owner=?",
                (outcome.status.value, _json(serialize_outcome(outcome)), _now(),
                 session_id, layer, idempotency_key, owner),
            ).rowcount
            row = connection.execute(
                "SELECT outcome_json FROM execution_outcomes_v13 WHERE session_id=? AND layer=? AND idempotency_key=?",
                (session_id, layer, idempotency_key),
            ).fetchone()
        if updated == 1:
            return outcome
        if row is not None and row["outcome_json"]:
            return deserialize_outcome(json.loads(row["outcome_json"]))
        raise RuntimeError("execution outcome claim was lost before terminal commit")

    def get(self, session_id: str, layer: str, idempotency_key: str) -> Optional[ExecutionOutcome]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT outcome_json FROM execution_outcomes_v13 WHERE session_id=? AND layer=? AND idempotency_key=?",
                (session_id, layer, idempotency_key),
            ).fetchone()
        if row is None or not row["outcome_json"]:
            return None
        return deserialize_outcome(json.loads(row["outcome_json"]))

    def latest(self, session_id: str) -> Optional[ExecutionOutcome]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT outcome_json FROM execution_outcomes_v13 "
                "WHERE session_id=? AND outcome_json IS NOT NULL ORDER BY updated_at DESC,id DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return deserialize_outcome(json.loads(row["outcome_json"])) if row else None


def deserialize_outcome(value: Mapping[str, Any]) -> ExecutionOutcome:
    observations = tuple(ToolObservation(**item) for item in value.get("observations", ()))
    allowed = {item.name for item in fields(ExecutionOutcome)}
    payload = {key: item for key, item in value.items() if key in allowed}
    payload["status"] = OutcomeStatus(str(payload["status"]))
    payload["observations"] = observations
    for key in ("failed_step_ids", "recovered_step_ids", "evidence"):
        payload[key] = tuple(payload.get(key, ()))
    return ExecutionOutcome(**payload)


def _process_exists(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
