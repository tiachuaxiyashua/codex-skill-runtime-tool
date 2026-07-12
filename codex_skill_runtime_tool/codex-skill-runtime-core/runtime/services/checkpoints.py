"""Durable explicit checkpoints for session, tool-call, and file state."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping

from runtime.state.database import StateDatabase


@dataclass(frozen=True)
class Checkpoint:
    id: str
    session_id: str
    label: str
    workspace: str
    status: str
    created_at: str
    updated_at: str


class CheckpointService:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()

    def create(self, session_id: str, *, workspace: Path, paths: Iterable[Path], label: str = "") -> Checkpoint:
        workspace = Path(workspace).resolve()
        files = [self._capture(workspace, path) for path in paths]
        with self.database.transaction(write=True) as connection:
            session = connection.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            if session is None:
                raise KeyError(session_id)
            tool_calls = [dict(row) for row in connection.execute(
                "SELECT * FROM tool_calls WHERE session_id=? ORDER BY created_at,id", (session_id,),
            )]
            snapshot = {
                "session": dict(session), "tool_calls": tool_calls, "files": files,
            }
            checkpoint_id = str(uuid.uuid4())
            now = _now()
            connection.execute(
                "INSERT INTO checkpoints_v16 VALUES(?,?,?,?,?,?,?,?)",
                (checkpoint_id, session_id, label, str(workspace), _json(snapshot), "READY", now, now),
            )
        return self.get(checkpoint_id)

    def get(self, checkpoint_id: str) -> Checkpoint:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM checkpoints_v16 WHERE id=?", (checkpoint_id,)).fetchone()
        if row is None:
            raise KeyError(checkpoint_id)
        return Checkpoint(row["id"], row["session_id"], row["label"], row["workspace"],
                          row["status"], row["created_at"], row["updated_at"])

    def rollback(self, checkpoint_id: str) -> Checkpoint:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM checkpoints_v16 WHERE id=?", (checkpoint_id,)).fetchone()
        if row is None:
            raise KeyError(checkpoint_id)
        if row["status"] not in {"READY", "ROLLED_BACK"}:
            raise ValueError(f"checkpoint is not restorable: {row['status']}")
        snapshot = json.loads(row["snapshot_json"])
        workspace = Path(row["workspace"]).resolve()
        self._restore_files(workspace, snapshot["files"])
        session = snapshot["session"]
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE sessions SET label=?,status=?,metadata_json=?,outcome_json=?,updated_at=? WHERE id=?",
                (session["label"], session["status"], session["metadata_json"], session["outcome_json"],
                 _now(), session["id"]),
            )
            connection.execute("DELETE FROM tool_calls WHERE session_id=?", (row["session_id"],))
            for tool_call in snapshot["tool_calls"]:
                columns = tuple(tool_call)
                connection.execute(
                    f"INSERT INTO tool_calls({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                    tuple(tool_call[column] for column in columns),
                )
            connection.execute(
                "UPDATE checkpoints_v16 SET status='ROLLED_BACK',updated_at=? WHERE id=?",
                (_now(), checkpoint_id),
            )
        return self.get(checkpoint_id)

    @staticmethod
    def _capture(workspace: Path, path: Path) -> Mapping[str, object]:
        resolved = Path(path)
        resolved = resolved.resolve() if resolved.is_absolute() else (workspace / resolved).resolve()
        try:
            relative = resolved.relative_to(workspace).as_posix()
        except ValueError as exc:
            raise ValueError(f"checkpoint path is outside workspace: {resolved}") from exc
        if resolved.exists() and not resolved.is_file():
            raise ValueError(f"checkpoint path is not a file: {resolved}")
        return {
            "path": relative,
            "exists": resolved.is_file(),
            "content": base64.b64encode(resolved.read_bytes()).decode("ascii") if resolved.is_file() else "",
            "mode": resolved.stat().st_mode & 0o777 if resolved.is_file() else None,
        }

    @staticmethod
    def _restore_files(workspace: Path, files: Iterable[Mapping[str, object]]) -> None:
        for item in files:
            target = (workspace / str(item["path"])).resolve()
            try:
                target.relative_to(workspace)
            except ValueError as exc:
                raise ValueError(f"checkpoint path escaped workspace: {target}") from exc
            if not item["exists"]:
                if target.exists():
                    if not target.is_file():
                        raise ValueError(f"checkpoint rollback target is not a file: {target}")
                    target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            content = base64.b64decode(str(item["content"]).encode("ascii"), validate=True)
            descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
            try:
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                if item.get("mode") is not None:
                    os.chmod(temporary, int(item["mode"]))
                os.replace(temporary, target)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
