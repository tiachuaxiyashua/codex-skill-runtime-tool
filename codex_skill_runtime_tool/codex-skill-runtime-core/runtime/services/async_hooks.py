"""Durable asynchronous hook dispatch with lease fencing."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Tuple

from runtime.state.database import StateDatabase
from runtime.state.leases import Lease, LeaseConflict, LeaseManager


TERMINAL = {"SUCCESS", "FAILED", "CANCELLED"}


@dataclass(frozen=True)
class AsyncHookRun:
    id: str
    event: str
    event_id: str
    correlation_id: str
    status: str
    payload: Mapping[str, Any]
    result: Mapping[str, Any] = None
    reason: str = None
    attempt: int = 0


class AsyncHookService:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.leases = LeaseManager(database)

    def dispatch(self, event: str, *, event_id: str, correlation_id: str,
                 payload: Mapping[str, Any], idempotency_key: str) -> AsyncHookRun:
        if not all((event, event_id, correlation_id, idempotency_key)):
            raise ValueError("event, event_id, correlation_id and idempotency_key are required")
        now = _now()
        with self.database.transaction(write=True) as connection:
            row = connection.execute(
                "SELECT * FROM async_hook_runs_v7 WHERE idempotency_key=?", (idempotency_key,),
            ).fetchone()
            if row is None:
                run_id = uuid.uuid4().hex
                connection.execute(
                    "INSERT INTO async_hook_runs_v7 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, event, event_id, correlation_id, idempotency_key, _json(payload),
                     "QUEUED", None, None, 0, now, now),
                )
                row = connection.execute("SELECT * FROM async_hook_runs_v7 WHERE id=?", (run_id,)).fetchone()
        return _run(row)

    def dispatch_request(self, event: str, *, event_id: str, correlation_id: str,
                         request: Mapping[str, Any], idempotency_key: str) -> AsyncHookRun:
        run = self.dispatch(
            event, event_id=event_id, correlation_id=correlation_id,
            payload={"request_type": request.get("handler_type")},
            idempotency_key=idempotency_key,
        )
        now = _now()
        encoded = _json(request)
        with self.database.transaction(write=True) as connection:
            existing = connection.execute(
                "SELECT request_json FROM async_hook_requests_v8 WHERE run_id=?", (run.id,),
            ).fetchone()
            if existing is None:
                connection.execute(
                    "INSERT INTO async_hook_requests_v8 VALUES(?,?,?,?,?,?,?,?)",
                    (run.id, encoded, 0, None, None, None, now, now),
                )
            elif existing["request_json"] != encoded:
                raise ValueError(f"idempotency key reused with a different async hook request: {idempotency_key}")
        return run

    def request(self, run_id: str) -> Mapping[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT request_json FROM async_hook_requests_v8 WHERE run_id=?", (run_id,),
            ).fetchone()
        if row is None:
            raise KeyError(run_id)
        return json.loads(row["request_json"])

    def queued(self) -> Tuple[str, ...]:
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT h.id FROM async_hook_runs_v7 h JOIN async_hook_requests_v8 r ON r.run_id=h.id "
                "WHERE h.status='QUEUED' ORDER BY h.created_at,h.id"
            ).fetchall()
        return tuple(row["id"] for row in rows)

    def reserve_launch(self, run_id: str, *, recovery: bool = False) -> bool:
        with self.database.transaction(write=True) as connection:
            run = connection.execute(
                "SELECT status FROM async_hook_runs_v7 WHERE id=?", (run_id,),
            ).fetchone()
            if run is None:
                raise KeyError(run_id)
            if run["status"] in TERMINAL:
                return False
            clause = "" if recovery else " AND launch_generation=0"
            cursor = connection.execute(
                "UPDATE async_hook_requests_v8 SET launch_generation=launch_generation+1,updated_at=? "
                f"WHERE run_id=?{clause}", (_now(), run_id),
            )
        return cursor.rowcount == 1

    def recover_launches(self) -> Tuple[str, ...]:
        self.recover_expired()
        values = []
        for run_id in self.queued():
            if self.reserve_launch(run_id, recovery=True):
                values.append(run_id)
        return tuple(values)

    def execute(self, run_id: str, *, owner: str, ttl_seconds: float = 60.0) -> AsyncHookRun:
        request = self.request(run_id)
        try:
            handler_timeout = float(request.get("timeout", 10))
        except (TypeError, ValueError):
            handler_timeout = 10.0
        lease = self.claim(run_id, owner, ttl_seconds=max(ttl_seconds, handler_timeout + 30.0))
        try:
            handler_type = str(request.get("handler_type", ""))
            if handler_type != "command":
                raise ValueError(f"unsupported async hook type: {handler_type or '<missing>'}")
            timeout = handler_timeout
            if timeout <= 0:
                raise ValueError("async hook timeout must be positive")
            env = {**os.environ, **{
                str(key): str(value) for key, value in dict(request.get("env") or {}).items()
            }}
            argv = request.get("argv")
            command = [str(item) for item in argv] if isinstance(argv, list) else str(request.get("command", ""))
            process_options = {
                "cwd": str(request.get("cwd") or os.getcwd()),
                "stdin": subprocess.PIPE,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "shell": not isinstance(command, list),
                "env": env,
            }
            if os.name == "nt":
                process_options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                process_options["start_new_session"] = True
            process = subprocess.Popen(
                command,
                **process_options,
            )
            with self.database.transaction(write=True) as connection:
                cursor = connection.execute(
                    "UPDATE async_hook_requests_v8 SET worker_pid=?,worker_owner=?,fencing_token=?,updated_at=? "
                    "WHERE run_id=? AND EXISTS(SELECT 1 FROM async_hook_runs_v7 WHERE id=? AND status='RUNNING')",
                    (process.pid, owner, lease.fencing_token, _now(), run_id, run_id),
                )
            if cursor.rowcount != 1:
                _terminate_process_group(process.pid)
                process.wait(timeout=5)
                return self.get(run_id)
            try:
                stdout, stderr = process.communicate(
                    input=str(request.get("stdin", "")), timeout=timeout,
                )
            except subprocess.TimeoutExpired as exc:
                _terminate_process_group(process.pid)
                stdout, stderr = process.communicate(timeout=5)
                current = self.get(run_id)
                if current.status in TERMINAL:
                    return current
                return self.complete(
                    run_id, owner, lease.fencing_token,
                    {"returncode": 124, "stdout": stdout or _timeout_text(exc.stdout),
                     "stderr": stderr or _timeout_text(exc.stderr),
                     "error": f"timeout after {exc.timeout} seconds"},
                    status="FAILED",
                )
            current = self.get(run_id)
            if current.status in TERMINAL:
                return current
            result = {
                "returncode": process.returncode,
                "stdout": stdout,
                "stderr": stderr,
                "handler_type": handler_type,
            }
            return self.complete(
                run_id, owner, lease.fencing_token, result,
                status="SUCCESS" if process.returncode == 0 else "FAILED",
            )
        except Exception as exc:
            current = self.get(run_id)
            if current.status in TERMINAL:
                return current
            return self.complete(
                run_id, owner, lease.fencing_token,
                {"returncode": 1, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}"},
                status="FAILED",
            )

    def claim(self, run_id: str, owner: str, *, ttl_seconds: float) -> Lease:
        run = self.get(run_id)
        if run.status in TERMINAL:
            raise LeaseConflict(f"async hook {run_id!r} is terminal")
        lease = self.leases.claim(f"async-hook:{run_id}", owner, ttl_seconds=ttl_seconds)
        try:
            with self.database.transaction(write=True) as connection:
                cursor = connection.execute(
                    "UPDATE async_hook_runs_v7 SET status='RUNNING',attempt=attempt+1,updated_at=? "
                    "WHERE id=? AND status IN ('QUEUED','RUNNING')",
                    (_now(), run_id),
                )
                if cursor.rowcount != 1:
                    raise LeaseConflict(f"async hook {run_id!r} became terminal")
        except Exception:
            try:
                self.leases.release(lease.resource, owner, lease.fencing_token)
            except (KeyError, LeaseConflict):
                pass
            raise
        return lease

    def complete(self, run_id: str, owner: str, fencing_token: int,
                 result: Mapping[str, Any], *, status: str = "SUCCESS") -> AsyncHookRun:
        if status not in {"SUCCESS", "FAILED"}:
            raise ValueError(f"invalid hook completion status: {status}")
        resource = f"async-hook:{run_id}"
        now_epoch = time.time()
        with self.database.transaction(write=True) as connection:
            run = connection.execute("SELECT status FROM async_hook_runs_v7 WHERE id=?", (run_id,)).fetchone()
            lease = connection.execute("SELECT * FROM leases WHERE resource=?", (resource,)).fetchone()
            if run is None:
                raise KeyError(run_id)
            if run["status"] in TERMINAL or lease is None or lease["owner"] != owner \
                    or lease["fencing_token"] != fencing_token or lease["expires_at"] <= now_epoch:
                raise LeaseConflict(f"stale async hook completion for {run_id!r}")
            connection.execute(
                "UPDATE async_hook_runs_v7 SET status=?,result_json=?,updated_at=? WHERE id=?",
                (status, _json(result), _now(), run_id),
            )
            connection.execute(
                "DELETE FROM leases WHERE resource=? AND owner=? AND fencing_token=?",
                (resource, owner, fencing_token),
            )
        return self.get(run_id)

    def cancel(self, run_id: str, *, reason: str) -> AsyncHookRun:
        worker_pid = None
        with self.database.transaction(write=True) as connection:
            row = connection.execute("SELECT status FROM async_hook_runs_v7 WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            if row["status"] not in TERMINAL:
                connection.execute(
                    "UPDATE async_hook_runs_v7 SET status='CANCELLED',reason=?,updated_at=? WHERE id=?",
                    (reason, _now(), run_id),
                )
                connection.execute("DELETE FROM leases WHERE resource=?", (f"async-hook:{run_id}",))
                worker = connection.execute(
                    "SELECT worker_pid FROM async_hook_requests_v8 WHERE run_id=?", (run_id,),
                ).fetchone()
                worker_pid = int(worker["worker_pid"]) if worker and worker["worker_pid"] else None
                connection.execute(
                    "UPDATE async_hook_requests_v8 SET worker_pid=NULL,worker_owner=NULL,fencing_token=NULL,updated_at=? "
                    "WHERE run_id=?", (_now(), run_id),
                )
        if worker_pid is not None:
            _terminate_process_group(worker_pid)
        return self.get(run_id)

    def worker_pid(self, run_id: str) -> Optional[int]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT worker_pid FROM async_hook_requests_v8 WHERE run_id=?", (run_id,),
            ).fetchone()
        if row is None:
            raise KeyError(run_id)
        return int(row["worker_pid"]) if row["worker_pid"] else None

    def recover_expired(self) -> Tuple[str, ...]:
        now_epoch = time.time()
        with self.database.transaction(write=True) as connection:
            rows = connection.execute(
                "SELECT h.id FROM async_hook_runs_v7 h JOIN leases l ON l.resource='async-hook:'||h.id "
                "WHERE h.status='RUNNING' AND l.expires_at<=? ORDER BY h.id", (now_epoch,),
            ).fetchall()
            ids = tuple(row["id"] for row in rows)
            connection.executemany(
                "UPDATE async_hook_runs_v7 SET status='QUEUED',updated_at=? WHERE id=? AND status='RUNNING'",
                ((_now(), run_id) for run_id in ids),
            )
        return ids

    def get(self, run_id: str) -> AsyncHookRun:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM async_hook_runs_v7 WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return _run(row)


def _run(row):
    return AsyncHookRun(
        row["id"], row["event"], row["event_id"], row["correlation_id"], row["status"],
        json.loads(row["payload_json"]), json.loads(row["result_json"]) if row["result_json"] else None,
        row["reason"], row["attempt"],
    )


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _timeout_text(value: Any) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)


def _terminate_process_group(pid: int) -> None:
    try:
        if os.name == "nt":
            os.kill(pid, signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
