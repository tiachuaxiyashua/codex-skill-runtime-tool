"""Versioned runtime memory scopes with promotion and tombstones."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Tuple

from runtime.state.database import StateDatabase


SCOPES = {"turn", "session", "project", "user", "agent"}
SOURCE_PRIORITY = {"artifact": 4, "user": 3, "tool": 2, "model": 1}


class MemoryConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class MemoryFact:
    id: str
    scope: str
    scope_id: str
    key: str
    value: Any
    source: str
    artifact_id: str
    version: int
    forgotten: bool = False
    promoted_from: str = ""


class MemoryScopeService:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()

    def put(self, scope: str, scope_id: str, key: str, value: Any, *, source: str,
            expected_version: int, artifact_id: str = "", promoted_from: str = "") -> MemoryFact:
        _validate(scope, scope_id, key, source, expected_version)
        now = _now()
        with self.database.transaction(write=True) as connection:
            latest = connection.execute(
                "SELECT * FROM memory_facts_v9 WHERE scope=? AND scope_id=? AND key=? "
                "ORDER BY version DESC LIMIT 1", (scope, scope_id, key),
            ).fetchone()
            current_version = int(latest["version"]) if latest is not None else 0
            if current_version != expected_version:
                raise MemoryConflict(
                    f"stale memory version for {scope}:{scope_id}:{key}; "
                    f"expected {expected_version}, current {current_version}"
                )
            fact_id = uuid.uuid4().hex
            version = current_version + 1
            connection.execute(
                "INSERT INTO memory_facts_v9 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (fact_id, scope, scope_id, key, _json(value), source, artifact_id or None,
                 version, 0, promoted_from or None, now, now),
            )
        return self.get(fact_id)

    def get(self, fact_id: str) -> MemoryFact:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM memory_facts_v9 WHERE id=?", (fact_id,),
            ).fetchone()
        if row is None:
            raise KeyError(fact_id)
        return _fact(row)

    def list_scope(self, scope: str, scope_id: str) -> Tuple[MemoryFact, ...]:
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT m.* FROM memory_facts_v9 m JOIN ("
                "SELECT key,MAX(version) AS version FROM memory_facts_v9 WHERE scope=? AND scope_id=? GROUP BY key"
                ") latest ON latest.key=m.key AND latest.version=m.version "
                "WHERE m.scope=? AND m.scope_id=? AND m.forgotten=0 ORDER BY m.key",
                (scope, scope_id, scope, scope_id),
            ).fetchall()
        return tuple(_fact(row) for row in rows)

    def promote(self, fact_id: str, *, target_scope: str, target_id: str) -> MemoryFact:
        source = self.get(fact_id)
        latest = self._latest(target_scope, target_id, source.key)
        expected = latest.version if latest is not None else 0
        return self.put(
            target_scope, target_id, source.key, source.value, source=source.source,
            artifact_id=source.artifact_id, expected_version=expected, promoted_from=source.id,
        )

    def forget(self, fact_id: str, *, expected_version: int) -> MemoryFact:
        current = self.get(fact_id)
        latest = self._latest(current.scope, current.scope_id, current.key)
        if latest is None or latest.id != fact_id or latest.version != expected_version:
            raise MemoryConflict(f"stale memory forget for {fact_id!r}")
        now = _now()
        tombstone_id = uuid.uuid4().hex
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO memory_facts_v9 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (tombstone_id, current.scope, current.scope_id, current.key, _json(None),
                 current.source, current.artifact_id or None, expected_version + 1, 1,
                 current.id, now, now),
            )
        return self.get(tombstone_id)

    def resolve(self, scopes: Iterable[Tuple[str, str]]) -> Dict[str, MemoryFact]:
        candidates: Dict[str, MemoryFact] = {}
        for scope_index, (scope, scope_id) in enumerate(scopes):
            for fact in self.list_scope(scope, scope_id):
                rank = (SOURCE_PRIORITY.get(fact.source, 0), -scope_index, fact.version, fact.id)
                current = candidates.get(fact.key)
                if current is None:
                    candidates[fact.key] = fact
                    continue
                current_rank = (
                    SOURCE_PRIORITY.get(current.source, 0),
                    -next((i for i, pair in enumerate(scopes) if pair == (current.scope, current.scope_id)), 999),
                    current.version, current.id,
                )
                if rank > current_rank:
                    candidates[fact.key] = fact
        return candidates

    def _latest(self, scope: str, scope_id: str, key: str):
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM memory_facts_v9 WHERE scope=? AND scope_id=? AND key=? "
                "ORDER BY version DESC LIMIT 1", (scope, scope_id, key),
            ).fetchone()
        return _fact(row) if row is not None else None


def _validate(scope, scope_id, key, source, expected_version):
    if scope not in SCOPES or not scope_id or not key or not source or expected_version < 0:
        raise ValueError("valid scope, scope_id, key, source and expected_version are required")


def _fact(row) -> MemoryFact:
    return MemoryFact(
        str(row["id"]), str(row["scope"]), str(row["scope_id"]), str(row["key"]),
        json.loads(row["value_json"]), str(row["source"]), str(row["artifact_id"] or ""),
        int(row["version"]), bool(row["forgotten"]), str(row["promoted_from"] or ""),
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
