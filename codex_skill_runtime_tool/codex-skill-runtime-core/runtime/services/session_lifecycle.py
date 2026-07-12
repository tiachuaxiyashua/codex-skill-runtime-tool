"""Archive, restore, and soft-delete session lifecycle."""

from __future__ import annotations

from typing import Any, Mapping

from runtime.state.database import StateDatabase
from runtime.state.repository import StateRepository


class SessionLifecycleService:
    def __init__(self, database: StateDatabase) -> None:
        self.repository = StateRepository(database)

    def archive(self, session_id: str) -> Mapping[str, Any]:
        session = self._session(session_id)
        if session["status"] in {"running", "queued", "waiting_user"}:
            raise ValueError("active session cannot be archived")
        metadata = {**session["metadata"], "pre_archive_status": session["status"]}
        return self.repository.upsert_session(
            session_id, label=session["label"], status="archived", metadata=metadata,
            outcome=session["outcome"],
        )

    def restore(self, session_id: str) -> Mapping[str, Any]:
        session = self._session(session_id)
        if session["status"] != "archived":
            raise ValueError("only archived sessions can be restored")
        metadata = dict(session["metadata"])
        status = str(metadata.pop("pre_archive_status", "done"))
        return self.repository.upsert_session(
            session_id, label=session["label"], status=status, metadata=metadata,
            outcome=session["outcome"],
        )

    def soft_delete(self, session_id: str) -> Mapping[str, Any]:
        session = self._session(session_id)
        metadata = {**session["metadata"], "pre_delete_status": session["status"]}
        return self.repository.upsert_session(
            session_id, label=session["label"], status="deleted", metadata=metadata,
            outcome=session["outcome"],
        )

    def _session(self, session_id: str) -> Mapping[str, Any]:
        session = self.repository.get_session(session_id)
        if session is None:
            raise KeyError(f"unknown session {session_id!r}")
        return session
