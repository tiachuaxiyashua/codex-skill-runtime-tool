"""Explicit, preflighted session component/provider migration."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Mapping

from runtime.state.database import StateDatabase
from runtime.state.repository import StateRepository


@dataclass(frozen=True)
class SessionMigration:
    migration_id: str
    session_id: str
    metadata: Mapping[str, Any]


class SessionMigrationService:
    def __init__(self, database: StateDatabase) -> None:
        self.repository = StateRepository(database)

    def migrate(
        self,
        session_id: str,
        *,
        provider: str,
        component_hash: str,
        target_capabilities: frozenset[str],
    ) -> SessionMigration:
        session = self._session(session_id)
        metadata = dict(session["metadata"])
        required = frozenset(str(item) for item in metadata.get("required_capabilities", ()))
        missing = tuple(sorted(required - target_capabilities))
        if missing:
            raise ValueError(f"missing target capabilities: {', '.join(missing)}")
        migration_id = str(uuid.uuid4())
        history = dict(metadata.get("migration_snapshots") or {})
        history[migration_id] = {"metadata": metadata, "status": session["status"]}
        updated = {
            **metadata,
            "provider": provider,
            "component_hash": component_hash,
            "migration_snapshots": history,
            "active_migration_id": migration_id,
        }
        self.repository.upsert_session(
            session_id, label=session["label"], status=session["status"],
            metadata=updated, outcome=session["outcome"],
        )
        self.repository.append_event(
            session_id, "session.migrated", "Session provider/component migrated",
            {"migration_id": migration_id, "provider": provider, "component_hash": component_hash},
            idempotency_key=f"migration:{migration_id}",
        )
        return SessionMigration(migration_id, session_id, updated)

    def rollback(self, session_id: str, migration_id: str) -> SessionMigration:
        session = self._session(session_id)
        history = dict(session["metadata"].get("migration_snapshots") or {})
        snapshot = history.get(migration_id)
        if not isinstance(snapshot, dict):
            raise KeyError(f"unknown migration {migration_id!r}")
        restored = dict(snapshot.get("metadata") or {})
        self.repository.upsert_session(
            session_id, label=session["label"], status=str(snapshot.get("status") or session["status"]),
            metadata=restored, outcome=session["outcome"],
        )
        self.repository.append_event(
            session_id, "session.migration_rolled_back", "Session migration rolled back",
            {"migration_id": migration_id}, idempotency_key=f"migration-rollback:{migration_id}",
        )
        return SessionMigration(migration_id, session_id, restored)

    def _session(self, session_id: str) -> Mapping[str, Any]:
        session = self.repository.get_session(session_id)
        if session is None:
            raise KeyError(f"unknown session {session_id!r}")
        return session
