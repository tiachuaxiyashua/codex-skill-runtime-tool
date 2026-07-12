"""Durable host-neutral approval lifecycle backed by the Decision Inbox."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Tuple

from runtime.services.decision_inbox import DecisionConflict, DecisionInboxService
from runtime.state.database import StateDatabase


class ApprovalConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Approval:
    id: str
    session_id: str
    operation: str
    scope: Mapping[str, Any]
    prompt: str
    status: str
    expires_at: float
    actor: str = ""


class ApprovalService:
    def __init__(self, database: StateDatabase, *, clock: Callable[[], float] = time.time) -> None:
        self.database = database
        self.inbox = DecisionInboxService(database)
        self.clock = clock

    def request(self, session_id: str, *, operation: str, scope: Mapping[str, Any],
                prompt: str, expires_in: float, idempotency_key: str) -> Approval:
        if not operation or expires_in <= 0:
            raise ValueError("operation and a positive expires_in are required")
        with self.database.transaction() as connection:
            existing = connection.execute(
                "SELECT id,prompt,options_json FROM decision_inbox_v9 "
                "WHERE session_id=? AND idempotency_key=?",
                (session_id, idempotency_key),
            ).fetchone()
        if existing is not None:
            envelope = _envelope(existing["options_json"])
            if (not envelope or existing["prompt"] != prompt
                    or envelope.get("operation") != operation
                    or envelope.get("scope", {}) != dict(scope)):
                raise ApprovalConflict("idempotency key reused with a different approval payload")
            return self.get(str(existing["id"]))
        envelope = {
            "kind": "approval", "operation": operation, "scope": dict(scope),
            "expires_at": self.clock() + float(expires_in),
        }
        try:
            decision = self.inbox.ask(
                session_id, prompt=prompt, options=(envelope,), idempotency_key=idempotency_key,
            )
        except DecisionConflict as exc:
            raise ApprovalConflict(str(exc)) from exc
        return self._project(decision)

    def decide(self, approval_id: str, *, decision: str, actor: str) -> Approval:
        normalized = decision.strip().lower()
        if normalized not in {"allow", "deny"}:
            raise ValueError("approval decision must be allow or deny")
        current = self.get(approval_id)
        if current.status != "PENDING":
            raise ApprovalConflict(f"approval {approval_id!r} is already terminal")
        try:
            value = self.inbox.answer(approval_id, answer=normalized, actor=actor)
        except DecisionConflict as exc:
            raise ApprovalConflict(str(exc)) from exc
        return self._project(value)

    def get(self, approval_id: str) -> Approval:
        self._expire()
        return self._project(self.inbox.get(approval_id))

    def pending(self, session_id: str) -> Tuple[Approval, ...]:
        self._expire(session_id=session_id)
        return tuple(self._project(item) for item in self.inbox.pending(session_id)
                     if self._is_approval(item))

    def _expire(self, *, session_id: str = "") -> None:
        now = self.clock()
        with self.database.transaction(write=True) as connection:
            rows = connection.execute(
                "SELECT id,options_json FROM decision_inbox_v9 WHERE status='PENDING' "
                + ("AND session_id=?" if session_id else ""),
                (session_id,) if session_id else (),
            ).fetchall()
            for row in rows:
                envelope = _envelope(row["options_json"])
                if envelope and float(envelope.get("expires_at", 0)) <= now:
                    connection.execute(
                        "UPDATE decision_inbox_v9 SET status='CANCELLED',actor='runtime:expired',updated_at=? "
                        "WHERE id=? AND status='PENDING'", (str(now), row["id"]),
                    )

    @staticmethod
    def _is_approval(decision) -> bool:
        return bool(decision.options and isinstance(decision.options[0], dict)
                    and decision.options[0].get("kind") == "approval")

    @staticmethod
    def _project(decision) -> Approval:
        if not ApprovalService._is_approval(decision):
            raise KeyError(f"decision {decision.id!r} is not an approval")
        envelope = decision.options[0]
        if decision.status == "ANSWERED":
            status = str(decision.answer).upper()
        elif decision.status == "CANCELLED" and decision.actor == "runtime:expired":
            status = "EXPIRED"
        else:
            status = decision.status
        return Approval(
            decision.id, decision.session_id, str(envelope["operation"]),
            dict(envelope.get("scope", {})), decision.prompt, status,
            float(envelope["expires_at"]), decision.actor,
        )


def _envelope(value: str):
    import json
    try:
        options = json.loads(value)
    except (TypeError, ValueError):
        return None
    if not isinstance(options, list) or not options or not isinstance(options[0], dict):
        return None
    return options[0] if options[0].get("kind") == "approval" else None
