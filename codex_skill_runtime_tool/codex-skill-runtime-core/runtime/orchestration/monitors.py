from __future__ import annotations

import json
import subprocess
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Tuple


@dataclass(frozen=True)
class Monitor:
    id: str
    name: str
    command: Tuple[str, ...]
    pid: int
    status: str
    timeout_seconds: float
    reason: str = ""


class MonitorService:
    def __init__(self, database) -> None:
        self.database = database
        self.database.initialize()
        self._processes = {}
        self._lock = threading.RLock()
        self._reconcile_lost_processes()

    def _reconcile_lost_processes(self) -> None:
        # stdout pipes cannot be reattached after this supervisor process is replaced.
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE monitors_v4 SET status='LOST',reason='supervisor restarted',updated_at=? "
                "WHERE status='RUNNING'",
                (_now(),),
            )

    def start(self, name, command, *, timeout_seconds=None):
        process = subprocess.Popen(
            list(command), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        monitor_id = str(uuid.uuid4())
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO monitors_v4 VALUES(?,?,?,?,?,?,?,?,?)",
                (monitor_id, name, json.dumps(command), process.pid, "RUNNING",
                 timeout_seconds, None, now, now),
            )
        with self._lock:
            self._processes[monitor_id] = process
        threading.Thread(target=self._read, args=(monitor_id, process), daemon=True).start()
        if timeout_seconds:
            timer = threading.Timer(timeout_seconds, lambda: self.stop(monitor_id, reason="timeout"))
            timer.daemon = True
            timer.start()
        return self.get(monitor_id)

    def _read(self, monitor_id, process) -> None:
        sequence = 0
        try:
            for line in process.stdout:
                sequence += 1
                with self.database.transaction(write=True) as connection:
                    connection.execute(
                        "INSERT OR IGNORE INTO monitor_events_v4(monitor_id,sequence,line,created_at) "
                        "VALUES(?,?,?,?)",
                        (monitor_id, sequence, line.rstrip("\r\n"), _now()),
                    )
            returncode = process.wait()
            with self.database.transaction(write=True) as connection:
                connection.execute(
                    "UPDATE monitors_v4 SET status=CASE WHEN status='RUNNING' THEN ? ELSE status END,"
                    "updated_at=? WHERE id=?",
                    ("COMPLETED" if returncode == 0 else "FAILED", _now(), monitor_id),
                )
        finally:
            if process.stdout is not None and not process.stdout.closed:
                process.stdout.close()
            with self._lock:
                self._processes.pop(monitor_id, None)

    def stop(self, monitor_id, *, reason="") -> None:
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE monitors_v4 SET status='STOPPED',reason=?,updated_at=? "
                "WHERE id=? AND status='RUNNING'",
                (reason, _now(), monitor_id),
            )
        with self._lock:
            process = self._processes.get(monitor_id)
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)

    def events(self, monitor_id):
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM monitor_events_v4 WHERE monitor_id=? ORDER BY sequence", (monitor_id,),
            ).fetchall()
        return tuple({"sequence": row["sequence"], "line": row["line"],
                      "created_at": row["created_at"]} for row in rows)

    def get(self, monitor_id):
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM monitors_v4 WHERE id=?", (monitor_id,)).fetchone()
        if row is None:
            raise KeyError(monitor_id)
        return Monitor(row["id"], row["name"], tuple(json.loads(row["command_json"])), row["pid"] or 0,
                       row["status"], row["timeout_seconds"] or 0, row["reason"] or "")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
