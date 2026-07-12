"""Durable metadata and live control for interactive process sessions."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from runtime.state.database import StateDatabase


@dataclass(frozen=True)
class ProcessSession:
    id: str
    command: tuple[str, ...]
    cwd: str
    pid: int
    status: str
    reason: str
    stdout: str = ""
    stderr: str = ""


class ProcessSessionService:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()
        self._processes = {}
        self._conditions = {}
        self._workers = {}
        self._lock = threading.RLock()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE process_sessions_v15 SET status='LOST',reason='supervisor restarted',updated_at=? "
                "WHERE status='RUNNING'", (_now(),),
            )

    def start(self, command: Sequence[str], *, cwd: Path) -> ProcessSession:
        if not command:
            raise ValueError("process command is required")
        kwargs = {
            "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
            "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1,
            "cwd": str(Path(cwd).resolve()),
        }
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        process = subprocess.Popen(list(command), **kwargs)
        session_id = str(uuid.uuid4())
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO process_sessions_v15 VALUES(?,?,?,?,?,?,?,?)",
                (session_id, _json(list(command)), str(Path(cwd).resolve()), process.pid,
                 "RUNNING", "", now, now),
            )
        condition = threading.Condition()
        with self._lock:
            self._processes[session_id] = process
            self._conditions[session_id] = condition
        workers = [
            threading.Thread(
                target=self._read_stream, args=(session_id, stream_name, stream, condition), daemon=True,
                name=f"process-{session_id}-{stream_name}",
            )
            for stream_name, stream in (("stdout", process.stdout), ("stderr", process.stderr))
        ]
        workers.append(threading.Thread(
            target=self._wait, args=(session_id, process, condition), daemon=True,
            name=f"process-{session_id}-wait",
        ))
        with self._lock:
            self._workers[session_id] = tuple(workers)
        for worker in workers:
            worker.start()
        return self.get(session_id)

    def write(self, session_id: str, text: str) -> None:
        process = self._live_process(session_id)
        if process.stdin is None:
            raise RuntimeError("process stdin is unavailable")
        process.stdin.write(text)
        process.stdin.flush()

    def read_until(self, session_id: str, marker: str, *, timeout_seconds: float) -> ProcessSession:
        deadline = time.monotonic() + timeout_seconds
        with self._lock:
            condition = self._conditions.get(session_id)
        if condition is None:
            raise KeyError(session_id)
        with condition:
            while True:
                current = self.get(session_id)
                if marker in current.stdout or marker in current.stderr:
                    return current
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"process output did not contain {marker!r}")
                if current.status != "RUNNING":
                    raise RuntimeError(f"process closed before output marker: {current.status}")
                condition.wait(timeout=remaining)

    def stop(self, session_id: str, *, reason: str = "stopped") -> ProcessSession:
        process = self._live_process(session_id, required=False)
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE process_sessions_v15 SET status='STOPPED',reason=?,updated_at=? "
                "WHERE id=? AND status='RUNNING'", (reason, _now(), session_id),
            )
        if process is not None:
            _terminate(process)
            self._join_workers(session_id, timeout_seconds=3)
            self._close_streams(process)
        self._notify(session_id)
        return self.get(session_id)

    def get(self, session_id: str) -> ProcessSession:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM process_sessions_v15 WHERE id=?", (session_id,)).fetchone()
            output = connection.execute(
                "SELECT stream,text FROM process_output_v15 WHERE session_id=? ORDER BY sequence",
                (session_id,),
            ).fetchall()
        if row is None:
            raise KeyError(session_id)
        stdout = "".join(item["text"] for item in output if item["stream"] == "stdout")
        stderr = "".join(item["text"] for item in output if item["stream"] == "stderr")
        return ProcessSession(row["id"], tuple(json.loads(row["command_json"])), row["cwd"],
                              int(row["pid"] or 0), row["status"], row["reason"], stdout, stderr)

    def is_alive(self, session_id: str) -> bool:
        with self._lock:
            process = self._processes.get(session_id)
        return bool(process is not None and process.poll() is None)

    def _read_stream(self, session_id, stream_name, stream, condition) -> None:
        if stream is None:
            return
        try:
            for text in stream:
                with self.database.transaction(write=True) as connection:
                    sequence = int(connection.execute(
                        "SELECT COALESCE(MAX(sequence),0)+1 FROM process_output_v15 WHERE session_id=?",
                        (session_id,),
                    ).fetchone()[0])
                    connection.execute(
                        "INSERT INTO process_output_v15(session_id,sequence,stream,text,created_at) VALUES(?,?,?,?,?)",
                        (session_id, sequence, stream_name, text, _now()),
                    )
                with condition:
                    condition.notify_all()
        finally:
            stream.close()

    def _wait(self, session_id: str, process: subprocess.Popen, condition: threading.Condition) -> None:
        returncode = process.wait()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE process_sessions_v15 SET status=CASE WHEN status='RUNNING' THEN ? ELSE status END,"
                "reason=CASE WHEN status='RUNNING' THEN ? ELSE reason END,updated_at=? WHERE id=?",
                ("COMPLETED" if returncode == 0 else "FAILED", f"exit {returncode}", _now(), session_id),
            )
        with condition:
            condition.notify_all()

    def _live_process(self, session_id: str, *, required: bool = True):
        with self._lock:
            process = self._processes.get(session_id)
        if process is None or process.poll() is not None:
            if required:
                raise RuntimeError(f"process session is not running: {session_id}")
            return None
        return process

    def _notify(self, session_id: str) -> None:
        with self._lock:
            condition = self._conditions.get(session_id)
        if condition is not None:
            with condition:
                condition.notify_all()

    def _join_workers(self, session_id: str, *, timeout_seconds: float) -> None:
        with self._lock:
            workers = self._workers.get(session_id, ())
        deadline = time.monotonic() + timeout_seconds
        for worker in workers:
            worker.join(timeout=max(0.0, deadline - time.monotonic()))
        alive = [worker.name for worker in workers if worker.is_alive()]
        if alive:
            raise TimeoutError(f"process session workers did not stop: {', '.join(alive)}")
        with self._lock:
            self._workers.pop(session_id, None)

    @staticmethod
    def _close_streams(process: subprocess.Popen) -> None:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None and not stream.closed:
                stream.close()


def _terminate(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        process.terminate()
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            process.kill()
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                return
        process.wait(timeout=2)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
