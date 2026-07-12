from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping


TERMINAL_STATUSES = {"COMPLETED", "FAILED", "CANCELLED", "EXPIRED"}


@dataclass(frozen=True)
class McpTask:
    id: str
    server: str
    status: str
    result: Mapping[str, Any]
    metadata: Mapping[str, Any]


class McpTaskLedger:
    """Persistent exactly-once terminal projection for MCP long-running tasks."""

    def __init__(self, database) -> None:
        self.database = database
        self.database.initialize()

    def start(self, task_id: str, *, server: str, metadata: Mapping[str, Any]) -> McpTask:
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO jobs(id,operation,status,command_json,cwd,updated_at,metadata_json) "
                "VALUES(?,?,?,?,?,?,?)",
                (task_id, f"mcp:{server}", "RUNNING", "[]", "", now, _json(metadata)),
            )
        return self.get(task_id)

    def terminal(self, task_id: str, status: str, result: Mapping[str, Any]) -> McpTask:
        if status not in TERMINAL_STATUSES:
            raise ValueError(f"invalid MCP task terminal status: {status}")
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE jobs SET status=?,metadata_json=json_set(metadata_json,'$.result',json(?)),"
                "finished_at=?,updated_at=? WHERE id=? AND status='RUNNING'",
                (status, _json(result), now, now, task_id),
            )
            row = connection.execute("SELECT * FROM jobs WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return _task(row)

    def get(self, task_id: str) -> McpTask:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return _task(row)


def _task(row) -> McpTask:
    metadata = json.loads(row["metadata_json"])
    result = metadata.pop("result", {})
    operation = str(row["operation"])
    server = operation.split(":", 1)[1] if ":" in operation else operation
    return McpTask(row["id"], server, row["status"], result, metadata)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
