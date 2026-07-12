"""Durable multi-question decision inbox."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Tuple

from runtime.state.database import StateDatabase


class DecisionConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Decision:
    id: str
    session_id: str
    prompt: str
    options: Tuple[Any, ...]
    status: str
    answer: Any = None
    actor: str = ""


class DecisionInboxService:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()

    def ask(self, session_id: str, *, prompt: str, options=(),
            idempotency_key: str) -> Decision:
        if not session_id or not prompt or not idempotency_key:
            raise ValueError("session_id, prompt and idempotency_key are required")
        encoded_options = _json(tuple(options))
        now = _now()
        with self.database.transaction(write=True) as connection:
            row = connection.execute(
                "SELECT * FROM decision_inbox_v9 WHERE session_id=? AND idempotency_key=?",
                (session_id, idempotency_key),
            ).fetchone()
            if row is None:
                decision_id = uuid.uuid4().hex
                connection.execute(
                    "INSERT INTO decision_inbox_v9 VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (decision_id, session_id, idempotency_key, prompt, encoded_options,
                     "PENDING", None, None, now, now),
                )
                row = connection.execute(
                    "SELECT * FROM decision_inbox_v9 WHERE id=?", (decision_id,),
                ).fetchone()
            elif row["prompt"] != prompt or row["options_json"] != encoded_options:
                raise DecisionConflict("idempotency key reused with a different decision payload")
        return _decision(row)

    def answer(self, decision_id: str, *, answer: Any, actor: str) -> Decision:
        if not actor:
            raise ValueError("actor is required")
        with self.database.transaction(write=True) as connection:
            row = connection.execute(
                "SELECT status FROM decision_inbox_v9 WHERE id=?", (decision_id,),
            ).fetchone()
            if row is None:
                raise KeyError(decision_id)
            if row["status"] != "PENDING":
                raise DecisionConflict(f"decision {decision_id!r} is already terminal")
            connection.execute(
                "UPDATE decision_inbox_v9 SET status='ANSWERED',answer_json=?,actor=?,updated_at=? WHERE id=?",
                (_json(answer), actor, _now(), decision_id),
            )
        return self.get(decision_id)

    def cancel(self, decision_id: str, *, actor: str) -> Decision:
        with self.database.transaction(write=True) as connection:
            changed = connection.execute(
                "UPDATE decision_inbox_v9 SET status='CANCELLED',actor=?,updated_at=? "
                "WHERE id=? AND status='PENDING'", (actor, _now(), decision_id),
            ).rowcount
            if changed != 1:
                row = connection.execute(
                    "SELECT status FROM decision_inbox_v9 WHERE id=?", (decision_id,),
                ).fetchone()
                if row is None:
                    raise KeyError(decision_id)
                raise DecisionConflict(f"decision {decision_id!r} is already terminal")
        return self.get(decision_id)

    def get(self, decision_id: str) -> Decision:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM decision_inbox_v9 WHERE id=?", (decision_id,),
            ).fetchone()
        if row is None:
            raise KeyError(decision_id)
        return _decision(row)

    def pending(self, session_id: str) -> Tuple[Decision, ...]:
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM decision_inbox_v9 WHERE session_id=? AND status='PENDING' "
                "ORDER BY created_at,id", (session_id,),
            ).fetchall()
        return tuple(_decision(row) for row in rows)


def _decision(row) -> Decision:
    return Decision(
        str(row["id"]), str(row["session_id"]), str(row["prompt"]),
        tuple(json.loads(row["options_json"])), str(row["status"]),
        json.loads(row["answer_json"]) if row["answer_json"] is not None else None,
        str(row["actor"] or ""),
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
