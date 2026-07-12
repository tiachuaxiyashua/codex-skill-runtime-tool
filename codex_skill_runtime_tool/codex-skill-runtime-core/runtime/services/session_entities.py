"""Transactional Session, Thread, Turn and Item entity graph."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Tuple

from runtime.state.database import StateDatabase


class SessionEntityConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Entity:
    id: str


@dataclass(frozen=True)
class SessionGraph:
    session: Mapping[str, Any]
    threads: Tuple[Mapping[str, Any], ...]
    turns: Tuple[Mapping[str, Any], ...]
    items: Tuple[Mapping[str, Any], ...]


class SessionEntityService:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()

    def create_session(self, session_id: str, *, label: str,
                       metadata: Mapping[str, Any] = None) -> Entity:
        if not session_id or not label:
            raise ValueError("session_id and label are required")
        now = _now()
        with self.database.transaction(write=True) as connection:
            try:
                connection.execute(
                    "INSERT INTO sessions(id,label,status,metadata_json,outcome_json,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (session_id, label, "RUNNING", _json(metadata or {}), None, now, now),
                )
            except Exception as exc:
                raise SessionEntityConflict(f"session already exists: {session_id}") from exc
        return Entity(session_id)

    def create_thread(self, thread_id: str, session_id: str, *, parent_id: str = None) -> Entity:
        now = _now()
        with self.database.transaction(write=True) as connection:
            session = connection.execute(
                "SELECT id FROM sessions WHERE id=?", (session_id,),
            ).fetchone()
            if session is None:
                raise SessionEntityConflict(f"session does not exist: {session_id}")
            if parent_id:
                parent = connection.execute(
                    "SELECT session_id FROM threads WHERE id=?", (parent_id,),
                ).fetchone()
                if parent is None or parent["session_id"] != session_id:
                    raise SessionEntityConflict("parent thread is missing or belongs to another session")
            try:
                connection.execute(
                    "INSERT INTO threads VALUES(?,?,?,?,?,?)",
                    (thread_id, session_id, parent_id, "RUNNING", now, now),
                )
            except Exception as exc:
                raise SessionEntityConflict(f"thread already exists: {thread_id}") from exc
        return Entity(thread_id)

    def create_turn(self, turn_id: str, thread_id: str, *, status: str) -> Entity:
        now = _now()
        with self.database.transaction(write=True) as connection:
            thread = connection.execute(
                "SELECT id FROM threads WHERE id=?", (thread_id,),
            ).fetchone()
            if thread is None:
                raise SessionEntityConflict(f"thread does not exist: {thread_id}")
            sequence = int(connection.execute(
                "SELECT COALESCE(MAX(sequence),0)+1 FROM turns WHERE thread_id=?", (thread_id,),
            ).fetchone()[0])
            try:
                connection.execute(
                    "INSERT INTO turns VALUES(?,?,?,?,?,?)",
                    (turn_id, thread_id, sequence, status, now, now),
                )
            except Exception as exc:
                raise SessionEntityConflict(f"turn already exists: {turn_id}") from exc
        return Entity(turn_id)

    def add_item(self, item_id: str, turn_id: str, *, type_: str,
                 payload: Mapping[str, Any]) -> Entity:
        with self.database.transaction(write=True) as connection:
            turn = connection.execute(
                "SELECT id FROM turns WHERE id=?", (turn_id,),
            ).fetchone()
            if turn is None:
                raise SessionEntityConflict(f"turn does not exist: {turn_id}")
            sequence = int(connection.execute(
                "SELECT COALESCE(MAX(sequence),0)+1 FROM items WHERE turn_id=?", (turn_id,),
            ).fetchone()[0])
            try:
                connection.execute(
                    "INSERT INTO items VALUES(?,?,?,?,?,?)",
                    (item_id, turn_id, sequence, type_, _json(payload), _now()),
                )
            except Exception as exc:
                raise SessionEntityConflict(f"item already exists: {item_id}") from exc
        return Entity(item_id)

    def snapshot(self, session_id: str) -> SessionGraph:
        with self.database.transaction() as connection:
            session = connection.execute(
                "SELECT * FROM sessions WHERE id=?", (session_id,),
            ).fetchone()
            threads = connection.execute(
                "SELECT * FROM threads WHERE session_id=? ORDER BY created_at,id", (session_id,),
            ).fetchall()
            turns = connection.execute(
                "SELECT t.* FROM turns t JOIN threads h ON h.id=t.thread_id "
                "WHERE h.session_id=? ORDER BY h.created_at,h.id,t.sequence", (session_id,),
            ).fetchall()
            items = connection.execute(
                "SELECT i.* FROM items i JOIN turns t ON t.id=i.turn_id "
                "JOIN threads h ON h.id=t.thread_id WHERE h.session_id=? "
                "ORDER BY h.created_at,h.id,t.sequence,i.sequence", (session_id,),
            ).fetchall()
        if session is None:
            raise KeyError(session_id)
        session_value = dict(session)
        session_value["metadata"] = json.loads(session_value.pop("metadata_json"))
        session_value["outcome"] = (
            json.loads(session_value.pop("outcome_json")) if session_value["outcome_json"] else None
        )
        item_values = []
        for row in items:
            value = dict(row)
            value["payload"] = json.loads(value.pop("payload_json"))
            item_values.append(value)
        return SessionGraph(
            session_value, tuple(dict(row) for row in threads),
            tuple(dict(row) for row in turns), tuple(item_values),
        )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
