"""Durable cross-layer traces with usage and cost projection."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Tuple

from runtime.state.database import StateDatabase


@dataclass(frozen=True)
class Span:
    id: str
    trace_id: str
    parent_span_id: str
    sequence: int
    kind: str
    name: str
    status: str
    usage: Mapping[str, Any]
    cost: Mapping[str, Any]
    attributes: Mapping[str, Any]


@dataclass(frozen=True)
class Trace:
    id: str
    session_id: str
    operation: str
    root_span_id: str
    attributes: Mapping[str, Any]
    spans: Tuple[Span, ...] = ()
    usage: Mapping[str, Any] = None
    cost: Mapping[str, Any] = None


class ObservabilityService:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()

    def start_trace(self, session_id: str, *, operation: str,
                    attributes: Mapping[str, Any] = None) -> Trace:
        if not session_id or not operation:
            raise ValueError("session_id and operation are required")
        trace_id, root_id, now = uuid.uuid4().hex, uuid.uuid4().hex, _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO traces_v10 VALUES(?,?,?,?,?,?,?)",
                (trace_id, session_id, operation, root_id, _json(attributes or {}), now, now),
            )
            connection.execute(
                "INSERT INTO trace_spans_v10 VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (root_id, trace_id, None, 1, "root", operation, "RUNNING", "{}", "{}",
                 _json(attributes or {}), now),
            )
        return self.get_trace(trace_id)

    def ensure_trace(self, session_id: str, *, operation: str = "runtime.session",
                     attributes: Mapping[str, Any] = None) -> Trace:
        try:
            return self.trace_for_session(session_id)
        except KeyError:
            pass
        with self.database.transaction(write=True) as connection:
            row = connection.execute(
                "SELECT id FROM traces_v10 WHERE session_id=? ORDER BY created_at,id LIMIT 1",
                (session_id,),
            ).fetchone()
            if row is not None:
                trace_id = str(row["id"])
            else:
                trace_id, root_id, now = uuid.uuid4().hex, uuid.uuid4().hex, _now()
                connection.execute(
                    "INSERT INTO traces_v10 VALUES(?,?,?,?,?,?,?)",
                    (trace_id, session_id, operation, root_id, _json(attributes or {}), now, now),
                )
                connection.execute(
                    "INSERT INTO trace_spans_v10 VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (root_id, trace_id, None, 1, "root", operation, "RUNNING", "{}", "{}",
                     _json(attributes or {}), now),
                )
        return self.get_trace(trace_id)

    def trace_for_session(self, session_id: str) -> Trace:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT id FROM traces_v10 WHERE session_id=? ORDER BY created_at,id LIMIT 1",
                (session_id,),
            ).fetchone()
        if row is None:
            raise KeyError(session_id)
        return self.get_trace(str(row["id"]))

    def record_span(self, trace_id: str, *, parent_span_id: str, kind: str, name: str,
                    status: str, usage: Mapping[str, Any], cost: Mapping[str, Any],
                    attributes: Mapping[str, Any]) -> Span:
        if not all((trace_id, parent_span_id, kind, name, status)):
            raise ValueError("trace, parent, kind, name and status are required")
        span_id, now = uuid.uuid4().hex, _now()
        with self.database.transaction(write=True) as connection:
            parent = connection.execute(
                "SELECT id FROM trace_spans_v10 WHERE id=? AND trace_id=?",
                (parent_span_id, trace_id),
            ).fetchone()
            if parent is None:
                raise ValueError("parent span is not part of trace")
            sequence = int(connection.execute(
                "SELECT COALESCE(MAX(sequence),0)+1 FROM trace_spans_v10 WHERE trace_id=?",
                (trace_id,),
            ).fetchone()[0])
            connection.execute(
                "INSERT INTO trace_spans_v10 VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (span_id, trace_id, parent_span_id, sequence, kind, name, status,
                 _json(usage or {}), _json(cost or {}), _json(attributes or {}), now),
            )
            connection.execute(
                "UPDATE traces_v10 SET updated_at=? WHERE id=?", (now, trace_id),
            )
        return self._span(span_id)

    def get_trace(self, trace_id: str) -> Trace:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM traces_v10 WHERE id=?", (trace_id,),
            ).fetchone()
            spans = connection.execute(
                "SELECT * FROM trace_spans_v10 WHERE trace_id=? ORDER BY sequence", (trace_id,),
            ).fetchall()
        if row is None:
            raise KeyError(trace_id)
        values = tuple(_span(item) for item in spans)
        usage = {}
        cost = {"status": "unknown"}
        for span in values:
            for key, value in span.usage.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    usage[key] = usage.get(key, 0) + value
            if span.cost:
                if isinstance(span.cost.get("amount"), (int, float)):
                    cost["amount"] = cost.get("amount", 0) + span.cost["amount"]
                    cost["status"] = "known"
                for key, value in span.cost.items():
                    if key not in {"amount"}:
                        cost[key] = value
        return Trace(
            str(row["id"]), str(row["session_id"]), str(row["operation"]),
            str(row["root_span_id"]), json.loads(row["attributes_json"]), values, usage, cost,
        )

    def _span(self, span_id: str) -> Span:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM trace_spans_v10 WHERE id=?", (span_id,),
            ).fetchone()
        if row is None:
            raise KeyError(span_id)
        return _span(row)


def _span(row) -> Span:
    return Span(
        str(row["id"]), str(row["trace_id"]), str(row["parent_span_id"] or ""),
        int(row["sequence"]), str(row["kind"]), str(row["name"]), str(row["status"]),
        json.loads(row["usage_json"]), json.loads(row["cost_json"]),
        json.loads(row["attributes_json"]),
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
