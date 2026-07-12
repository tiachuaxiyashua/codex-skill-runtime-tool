from __future__ import annotations

import argparse
import errno
import json
import os
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol, Sequence, Tuple

from runtime.state.database import StateDatabase
from runtime.state.leases import Lease, LeaseConflict, LeaseManager


TERMINAL = {"SUCCESS", "FAILED", "CANCELLED"}
OWNER_PREFIX = "runtime-owner:"


class RoutingLoopError(ValueError):
    pass


class RuntimeBridgeError(RuntimeError):
    pass


@dataclass(frozen=True)
class BackendResult:
    native_id: str
    status: str
    output: str = ""
    question: str = ""
    events: Tuple[Mapping[str, Any], ...] = ()
    artifacts: Tuple[Mapping[str, Any], ...] = ()


class RuntimeBackend(Protocol):
    def discover(self): ...
    def compatibility(self, component): ...
    def start(self, component, prompt, context): ...
    def continue_session(self, native_id, prompt, context): ...
    def answer(self, native_id, answer, context): ...
    def cancel(self, native_id): ...
    def artifacts(self, native_id): ...


@dataclass(frozen=True)
class BridgeSession:
    id: str
    native_id: str
    host: str
    thread_id: str
    component: str
    lineage: Tuple[str, ...]
    status: str
    pending_question: str = ""


@dataclass(frozen=True)
class BridgeEvent:
    cursor: int
    type: str
    payload: Mapping[str, Any]
    created_at: str


@dataclass(frozen=True)
class EventPage:
    items: Tuple[BridgeEvent, ...]
    next_cursor: int
    has_more: bool


class RuntimeMcpService:
    def __init__(self, database: StateDatabase, backend: RuntimeBackend, *, runtime_id: str,
                 max_lineage_depth: int = 4, background_launcher=None,
                 recover_background: bool = True, lease_ttl_seconds: float = 30.0) -> None:
        if max_lineage_depth < 1:
            raise ValueError("max_lineage_depth must be positive")
        self.database = database
        self.database.initialize()
        self.backend = backend
        self.runtime_id = runtime_id
        self.max_lineage_depth = max_lineage_depth
        self.background_launcher = background_launcher
        self.lease_ttl_seconds = lease_ttl_seconds
        self.leases = LeaseManager(database)
        self._result_lock = threading.RLock()
        self._background_lock = threading.RLock()
        self._background_threads = {}
        self._fail_orphaned_runs()
        if recover_background:
            self._recover_background_operations()

    def discover(self):
        return tuple(self.backend.discover())

    def compatibility(self, component: str):
        return dict(self.backend.compatibility(component))

    def start(self, *, component: str, prompt: str, host: str, thread_id: str,
              lineage: Sequence[str], background: bool = False) -> BridgeSession:
        lineage = tuple(str(item) for item in lineage)
        self._validate_lineage(lineage)
        session_id = str(uuid.uuid4())
        context = {"host": host, "thread_id": thread_id,
                   "lineage": (*lineage, self.runtime_id), "runtime_id": self.runtime_id,
                   "bridge_session_id": session_id}
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO runtime_bridge_sessions_v5 VALUES(?,?,?,?,?,?,?,?,?,?)",
                (session_id, _owner_marker(session_id), host, thread_id, component, _json(context["lineage"]),
                 "RUNNING", None, now, now),
            )
        if background:
            with self.database.transaction(write=True) as connection:
                connection.execute(
                    "INSERT INTO runtime_bridge_operations_v6"
                    "(session_id,request_json,status,attempt,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                    (session_id, _json({"component": component, "prompt": prompt, "context": context}),
                     "QUEUED", 0, now, now),
                )
            self._launch_background(session_id)
            return self.get(session_id)
        self._run_start(session_id, component, prompt, context)
        return self.get(session_id)

    def _run_start(self, session_id, component, prompt, context) -> None:
        try:
            result = self.backend.start(component, prompt, context)
            self._apply_result(session_id, result)
        except Exception as exc:
            self._commit_terminal(session_id, "FAILED", {
                "status": "FAILED", "error": f"{type(exc).__name__}: {exc}",
            })

    def operation(self, session_id: str) -> Mapping[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM runtime_bridge_operations_v6 WHERE session_id=?", (session_id,),
            ).fetchone()
        if row is None:
            raise KeyError(session_id)
        value = dict(row)
        value["request"] = json.loads(value.pop("request_json"))
        return value

    def claim_operation(self, session_id: str, owner: str, *, ttl_seconds: float = None) -> Lease:
        ttl = float(ttl_seconds or self.lease_ttl_seconds)
        now = time.time()
        resource = f"runtime-bridge:{session_id}"
        with self.database.transaction(write=True) as connection:
            operation = connection.execute(
                "SELECT operations.*,sessions.status AS session_status FROM runtime_bridge_operations_v6 operations "
                "JOIN runtime_bridge_sessions_v5 sessions ON sessions.id=operations.session_id "
                "WHERE operations.session_id=?", (session_id,),
            ).fetchone()
            if operation is None:
                raise KeyError(session_id)
            if operation["session_status"] in TERMINAL or operation["status"] not in {
                "QUEUED", "RUNNING", "COMMITTING",
            }:
                raise LeaseConflict(f"operation {session_id!r} is not claimable: {operation['status']}")
            current = connection.execute("SELECT * FROM leases WHERE resource=?", (resource,)).fetchone()
            if current is not None and float(current["expires_at"]) > now:
                raise LeaseConflict(f"lease {resource!r} is owned by {current['owner']!r}")
            token = int(current["fencing_token"]) + 1 if current is not None else 1
            metadata = {"session_id": session_id}
            connection.execute(
                """INSERT INTO leases(resource,owner,fencing_token,expires_at,heartbeat_at,metadata_json)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(resource) DO UPDATE SET owner=excluded.owner,
                   fencing_token=excluded.fencing_token,expires_at=excluded.expires_at,
                   heartbeat_at=excluded.heartbeat_at,metadata_json=excluded.metadata_json""",
                (resource, owner, token, now + ttl, now, _json(metadata)),
            )
            changed = connection.execute(
                "UPDATE runtime_bridge_operations_v6 SET status='RUNNING',attempt=attempt+1,"
                "owner=?,fencing_token=?,worker_pid=?,updated_at=? WHERE session_id=?",
                (owner, token, os.getpid(), _now(), session_id),
            ).rowcount
            if changed != 1:
                raise LeaseConflict(f"operation {session_id!r} could not be claimed")
            self._append_event_tx(connection, session_id, "worker_attempt", {
                "owner": owner, "fencing_token": token, "attempt": int(operation["attempt"]) + 1,
            })
        return Lease(resource, owner, token, now + ttl, now, metadata)

    def run_operation(self, session_id: str, *, owner: str = "") -> BridgeSession:
        owner = owner or f"worker:{os.getpid()}:{uuid.uuid4()}"
        lease = self.claim_operation(session_id, owner)
        stop = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat_operation,
            args=(session_id, owner, lease.fencing_token, stop), daemon=True,
        )
        heartbeat.start()
        try:
            request = self.operation(session_id)["request"]
            result = self.backend.start(request["component"], request["prompt"], request["context"])
            self.commit_worker_result(session_id, owner, lease.fencing_token, result)
        except LeaseConflict:
            raise
        except Exception as exc:
            self.commit_worker_result(session_id, owner, lease.fencing_token, BackendResult(
                _owner_marker(session_id), "FAILED", output=f"{type(exc).__name__}: {exc}",
            ))
        finally:
            stop.set()
            heartbeat.join(timeout=1)
            try:
                self.leases.release(f"runtime-bridge:{session_id}", owner, lease.fencing_token)
            except (KeyError, LeaseConflict):
                pass
        return self.get(session_id)

    def commit_worker_result(self, session_id: str, owner: str, fencing_token: int,
                             result: BackendResult) -> None:
        now = time.time()
        resource = f"runtime-bridge:{session_id}"
        with self.database.transaction(write=True) as connection:
            lease = connection.execute(
                "SELECT 1 FROM leases WHERE resource=? AND owner=? AND fencing_token=? AND expires_at>?",
                (resource, owner, fencing_token, now),
            ).fetchone()
            operation = connection.execute(
                "SELECT status FROM runtime_bridge_operations_v6 WHERE session_id=? AND owner=? "
                "AND fencing_token=?", (session_id, owner, fencing_token),
            ).fetchone()
            session = connection.execute(
                "SELECT status FROM runtime_bridge_sessions_v5 WHERE id=?", (session_id,),
            ).fetchone()
            if (lease is None or operation is None or operation["status"] != "RUNNING"
                    or session is None or session["status"] in TERMINAL):
                raise LeaseConflict(f"stale runtime bridge result for {session_id!r}")

            connection.execute(
                "UPDATE runtime_bridge_sessions_v5 SET native_id=?,updated_at=? WHERE id=?",
                (result.native_id, _now(), session_id),
            )
            for event in result.events:
                event = dict(event)
                kind = str(event.pop("type", "progress"))
                self._append_event_tx(connection, session_id, kind, event)
            if result.question:
                self._append_event_tx(connection, session_id, "question", {"question": result.question})
            for artifact in result.artifacts:
                self._append_event_tx(connection, session_id, "artifact", dict(artifact))
            if result.status in TERMINAL:
                connection.execute(
                    "UPDATE runtime_bridge_sessions_v5 SET status=?,pending_question=NULL,updated_at=? WHERE id=?",
                    (result.status, _now(), session_id),
                )
                self._append_event_tx(connection, session_id, "result", {
                    "status": result.status, "output": result.output,
                })
            else:
                connection.execute(
                    "UPDATE runtime_bridge_sessions_v5 SET status=?,pending_question=?,updated_at=? WHERE id=?",
                    (result.status, result.question or None, _now(), session_id),
                )
            connection.execute(
                "UPDATE runtime_bridge_operations_v6 SET status='DONE',updated_at=? WHERE session_id=?",
                (_now(), session_id),
            )
            released = connection.execute(
                "DELETE FROM leases WHERE resource=? AND owner=? AND fencing_token=?",
                (resource, owner, fencing_token),
            ).rowcount
            if released != 1:
                raise LeaseConflict(f"runtime bridge lease changed during terminal commit for {session_id!r}")

    def _heartbeat_operation(self, session_id: str, owner: str, fencing_token: int,
                             stop: threading.Event) -> None:
        interval = max(0.1, self.lease_ttl_seconds / 3)
        while not stop.wait(interval):
            if self.get(session_id).status == "CANCELLED":
                try:
                    self.backend.cancel(session_id)
                finally:
                    return
            try:
                self.leases.heartbeat(
                    f"runtime-bridge:{session_id}", owner, fencing_token,
                    ttl_seconds=self.lease_ttl_seconds,
                )
            except LeaseConflict:
                return

    def _launch_background(self, session_id: str) -> None:
        if self.background_launcher is not None:
            self.background_launcher(session_id)
            return
        thread = threading.Thread(
            target=self._run_background_operation, args=(session_id,),
            name=f"runtime-bridge-{session_id}", daemon=True,
        )
        with self._background_lock:
            self._background_threads[session_id] = thread
        thread.start()

    def wait_background(self, session_id: str, *, timeout: float = None) -> bool:
        with self._background_lock:
            thread = self._background_threads.get(session_id)
        if thread is None:
            return True
        thread.join(timeout=timeout)
        done = not thread.is_alive()
        if done:
            with self._background_lock:
                self._background_threads.pop(session_id, None)
        return done

    def _run_background_operation(self, session_id: str) -> None:
        try:
            self.run_operation(session_id)
        except LeaseConflict:
            return

    def _recover_background_operations(self) -> None:
        now = time.time()
        with self.database.transaction(write=True) as connection:
            rows = connection.execute(
                "SELECT operations.session_id,operations.status,leases.expires_at "
                "FROM runtime_bridge_operations_v6 operations LEFT JOIN leases "
                "ON leases.resource=('runtime-bridge:' || operations.session_id) "
                "JOIN runtime_bridge_sessions_v5 sessions ON sessions.id=operations.session_id "
                "WHERE operations.status IN ('QUEUED','RUNNING','COMMITTING') "
                "AND sessions.status NOT IN ('SUCCESS','FAILED','CANCELLED') ORDER BY operations.created_at"
            ).fetchall()
            recover = [str(row["session_id"]) for row in rows
                       if row["expires_at"] is None or float(row["expires_at"]) <= now]
            for session_id in recover:
                connection.execute(
                    "UPDATE runtime_bridge_operations_v6 SET status='QUEUED',updated_at=? WHERE session_id=?",
                    (_now(), session_id),
                )
        for session_id in recover:
            self._launch_background(session_id)

    def continue_session(self, session_id: str, prompt: str) -> BridgeSession:
        session = self.get(session_id)
        if session.status in TERMINAL:
            return session
        result = self.backend.continue_session(session.native_id, prompt, self._context(session))
        self._apply_result(session_id, result)
        return self.get(session_id)

    def answer(self, session_id: str, answer: str) -> BridgeSession:
        session = self.get(session_id)
        if session.status in TERMINAL:
            return session
        if session.status != "WAITING_USER":
            raise RuntimeBridgeError(f"session is not waiting for an answer: {session.status}")
        self._append_event(session_id, "answer", {"answer": answer})
        result = self.backend.answer(session.native_id, answer, self._context(session))
        self._apply_result(session_id, result)
        return self.get(session_id)

    def cancel(self, session_id: str) -> BridgeSession:
        with self._result_lock:
            session = self.get(session_id)
            if session.status in TERMINAL:
                return session
            cancel_id = session.id if str(session.native_id).startswith(OWNER_PREFIX) else session.native_id
            self._commit_terminal(session_id, "CANCELLED", {"status": "CANCELLED"})
            try:
                self.backend.cancel(cancel_id)
            except Exception as exc:
                self._append_event(session_id, "cancel_notification_failed", {
                    "error": f"{type(exc).__name__}: {exc}",
                })
            return self.get(session_id)

    def events(self, session_id: str, *, after_cursor: int = 0, limit: int = 100) -> EventPage:
        self.get(session_id)
        if after_cursor < 0 or limit < 1 or limit > 1000:
            raise ValueError("invalid event cursor or limit")
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM runtime_bridge_events_v5 WHERE session_id=? AND cursor>? "
                "ORDER BY cursor LIMIT ?", (session_id, after_cursor, limit + 1),
            ).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = tuple(BridgeEvent(row["cursor"], row["type"], json.loads(row["payload_json"]),
                                  row["created_at"]) for row in rows)
        return EventPage(items, items[-1].cursor if items else after_cursor, has_more)

    def artifacts(self, session_id: str):
        session = self.get(session_id)
        persisted = [event.payload for event in self.events(session_id, limit=1000).items
                     if event.type == "artifact"]
        if persisted:
            return tuple(persisted)
        return tuple(self.backend.artifacts(session.native_id))

    def get(self, session_id: str) -> BridgeSession:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM runtime_bridge_sessions_v5 WHERE id=?", (session_id,),
            ).fetchone()
        if row is None:
            raise KeyError(session_id)
        return BridgeSession(row["id"], row["native_id"], row["host"], row["thread_id"],
                             row["component"], tuple(json.loads(row["lineage_json"])), row["status"],
                             row["pending_question"] or "")

    def _validate_lineage(self, lineage: Tuple[str, ...]) -> None:
        if self.runtime_id in lineage:
            raise RoutingLoopError(f"runtime routing loop detected: {self.runtime_id}")
        if len(lineage) >= self.max_lineage_depth:
            raise RoutingLoopError(f"runtime routing depth exceeds {self.max_lineage_depth}")
        if len(set(lineage)) != len(lineage):
            raise RoutingLoopError("routing lineage already contains a cycle")

    def _context(self, session: BridgeSession):
        return {"host": session.host, "thread_id": session.thread_id, "lineage": session.lineage,
                "runtime_id": self.runtime_id, "bridge_session_id": session.id}

    def _apply_result(self, session_id: str, result: BackendResult) -> None:
        with self._result_lock:
            if self.get(session_id).status in TERMINAL:
                return
            self._apply_result_locked(session_id, result)

    def _apply_result_locked(self, session_id: str, result: BackendResult) -> None:
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE runtime_bridge_sessions_v5 SET native_id=?,updated_at=? WHERE id=?",
                (result.native_id, _now(), session_id),
            )
        for event in result.events:
            event = dict(event)
            kind = str(event.pop("type", "progress"))
            self._append_event(session_id, kind, event)
        if result.question:
            self._append_event(session_id, "question", {"question": result.question})
        for artifact in result.artifacts:
            self._append_event(session_id, "artifact", dict(artifact))
        if result.status in TERMINAL:
            self._commit_terminal(session_id, result.status,
                                  {"status": result.status, "output": result.output})
            return
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE runtime_bridge_sessions_v5 SET native_id=?,status=?,pending_question=?,updated_at=? "
                "WHERE id=? AND status NOT IN ('SUCCESS','FAILED','CANCELLED')",
                (result.native_id, result.status, result.question or None, _now(), session_id),
            )

    def _commit_terminal(self, session_id: str, status: str, payload: Mapping[str, Any]) -> None:
        with self.database.transaction(write=True) as connection:
            changed = connection.execute(
                "UPDATE runtime_bridge_sessions_v5 SET status=?,pending_question=NULL,updated_at=? "
                "WHERE id=? AND status NOT IN ('SUCCESS','FAILED','CANCELLED')",
                (status, _now(), session_id),
            ).rowcount
            if changed:
                connection.execute(
                    "UPDATE runtime_bridge_operations_v6 SET status='DONE',updated_at=? WHERE session_id=?",
                    (_now(), session_id),
                )
                self._append_event_tx(connection, session_id, "result", payload)

    def _fail_orphaned_runs(self) -> None:
        with self.database.transaction(write=True) as connection:
            rows = connection.execute(
                "SELECT sessions.id,sessions.native_id FROM runtime_bridge_sessions_v5 sessions "
                "LEFT JOIN runtime_bridge_operations_v6 operations ON operations.session_id=sessions.id "
                "WHERE sessions.status='RUNNING' AND operations.session_id IS NULL ORDER BY sessions.id",
            ).fetchall()
            for row in rows:
                if _owner_is_alive(row["native_id"]):
                    continue
                changed = connection.execute(
                    "UPDATE runtime_bridge_sessions_v5 SET status='FAILED',pending_question=NULL,updated_at=? "
                    "WHERE id=? AND status='RUNNING'",
                    (_now(), row["id"]),
                ).rowcount
                if changed:
                    self._append_event_tx(connection, row["id"], "result", {
                        "status": "FAILED",
                        "error": "runtime_bridge_worker_lost",
                        "message": "background execution cannot be reattached after runtime restart",
                    })

    def _append_event(self, session_id: str, type_: str, payload: Mapping[str, Any]) -> None:
        with self.database.transaction(write=True) as connection:
            self._append_event_tx(connection, session_id, type_, payload)

    @staticmethod
    def _append_event_tx(connection, session_id: str, type_: str, payload: Mapping[str, Any]) -> None:
        cursor = int(connection.execute(
            "SELECT COALESCE(MAX(cursor),0)+1 FROM runtime_bridge_events_v5 WHERE session_id=?",
            (session_id,),
        ).fetchone()[0])
        connection.execute(
            "INSERT INTO runtime_bridge_events_v5(session_id,cursor,type,payload_json,created_at) "
            "VALUES(?,?,?,?,?)", (session_id, cursor, type_, _json(payload), _now()),
        )


class ReferenceBackend:
    """Deterministic backend used for package and MCP protocol diagnostics."""

    def discover(self):
        return ({"name": "reference", "formats": ["claude", "codex"]},)

    def compatibility(self, component):
        return {"component": component, "status": "SUPPORTED"}

    def start(self, component, prompt, context):
        return BackendResult(str(uuid.uuid4()), "SUCCESS", output=f"reference:{prompt}")

    def continue_session(self, native_id, prompt, context):
        return BackendResult(native_id, "SUCCESS", output=f"reference:{prompt}")

    def answer(self, native_id, answer, context):
        return BackendResult(native_id, "SUCCESS", output=f"reference:{answer}")

    def cancel(self, native_id):
        return None

    def artifacts(self, native_id):
        return ()


class CodexSkillRuntimeBackend:
    """Project the existing CodexSkillRuntime facade into the bridge backend port."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime
        self._sessions = {}

    def discover(self):
        inspected = self.runtime.inspect()
        listings = inspected.get("skill_listings", ())
        if listings:
            return tuple(dict(item) for item in listings)
        return tuple({"name": name} for name in inspected.get("skills", ()))

    def compatibility(self, component):
        names = {str(item.get("name", "")) for item in self.discover()}
        return {"component": component, "status": "SUPPORTED" if component in names else "UNSUPPORTED"}

    def start(self, component, prompt, context):
        bridge_start = getattr(self.runtime, "run_skill_bridge", None)
        if bridge_start is not None:
            result = bridge_start(component, prompt, str(context.get("bridge_session_id") or ""))
        else:
            result = self.runtime.run_skill(component, prompt)
        return self._project(result)

    def continue_session(self, native_id, prompt, context):
        result = self.runtime.resume_session(native_id, prompt)
        return self._project(result)

    def answer(self, native_id, answer, context):
        result = self.runtime.answer_question(native_id, answer)
        return self._project(result)

    def cancel(self, native_id):
        cancel = getattr(self.runtime, "cancel_session", None)
        if cancel is None:
            raise RuntimeBridgeError("runtime backend does not support in-process cancellation")
        return cancel(native_id)

    def artifacts(self, native_id):
        result = self._sessions.get(native_id)
        if result is None:
            return ()
        return self._artifacts(result.session)

    def _project(self, result) -> BackendResult:
        session = result.session
        native_id = session.id
        self._sessions[native_id] = result
        question = self._pending_question(session)
        status = "WAITING_USER" if question else ("SUCCESS" if result.exit_code == 0 else "FAILED")
        output = str(getattr(result.primary, "last_message", "") or "")
        events = []
        try:
            rows = session.repository.list_events(native_id)
        except Exception:
            rows = []
        for row in rows:
            events.append({"type": "progress", "event_type": row.get("type", ""),
                           "message": row.get("message", ""), "payload": row.get("payload", {})})
        return BackendResult(native_id, status, output=output, question=question,
                             events=tuple(events), artifacts=self._artifacts(session))

    @staticmethod
    def _pending_question(session) -> str:
        path = session.path("pending-question.json")
        answer = session.path("pending-question-answer.json")
        if not path.exists() or answer.exists():
            return ""
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        return str(value.get("question", "")) if value.get("status") != "answered" else ""

    @staticmethod
    def _artifacts(session):
        path = session.path("artifacts.json")
        if not path.exists():
            return ()
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ()
        items = value.get("artifacts", ()) if isinstance(value, dict) else ()
        return tuple(dict(item) for item in items if isinstance(item, dict))


TOOL_NAMES = (
    "runtime_discover", "runtime_compatibility", "runtime_start", "runtime_continue",
    "runtime_answer", "runtime_events", "runtime_cancel", "runtime_artifacts",
)


def tool_descriptors():
    return tuple({"name": name, "description": name.replace("_", " "),
                  "inputSchema": {"type": "object"}} for name in TOOL_NAMES)


def dispatch_tool(service: RuntimeMcpService, name: str, arguments: Mapping[str, Any]):
    if name == "runtime_discover":
        return {"components": service.discover()}
    if name == "runtime_compatibility":
        return service.compatibility(str(arguments["component"]))
    if name == "runtime_start":
        value = service.start(component=str(arguments["component"]), prompt=str(arguments.get("prompt", "")),
                              host=str(arguments["host"]), thread_id=str(arguments["thread_id"]),
                              lineage=tuple(arguments.get("lineage", ())),
                              background=bool(arguments.get("background", False)))
        return _session_json(value)
    if name == "runtime_continue":
        return _session_json(service.continue_session(str(arguments["session_id"]),
                                                      str(arguments.get("prompt", ""))))
    if name == "runtime_answer":
        return _session_json(service.answer(str(arguments["session_id"]), str(arguments["answer"])))
    if name == "runtime_events":
        page = service.events(str(arguments["session_id"]), after_cursor=int(arguments.get("after_cursor", 0)),
                              limit=int(arguments.get("limit", 100)))
        return {"items": [_event_json(item) for item in page.items], "next_cursor": page.next_cursor,
                "has_more": page.has_more}
    if name == "runtime_cancel":
        return _session_json(service.cancel(str(arguments["session_id"])))
    if name == "runtime_artifacts":
        return {"artifacts": service.artifacts(str(arguments["session_id"]))}
    raise KeyError(name)


def serve_stdio(service: RuntimeMcpService) -> None:
    for line in sys.stdin:
        try:
            request = json.loads(line)
            identifier = request.get("id")
            method = request.get("method")
            if method == "initialize":
                result = {"protocolVersion": "2025-11-25", "serverInfo": {
                    "name": "universal-agent-runtime", "version": "1.0.0"},
                    "capabilities": {"tools": {"listChanged": False}}}
            elif method == "notifications/initialized":
                continue
            elif method == "tools/list":
                result = {"tools": tool_descriptors()}
            elif method == "tools/call":
                params = request.get("params", {})
                name = str(params.get("name", ""))
                if name not in TOOL_NAMES:
                    raise ValueError(f"unknown runtime tool: {name}")
                value = dispatch_tool(service, name, params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                          "structuredContent": value, "isError": False}
            else:
                raise ValueError(f"unsupported MCP method: {method}")
            _send({"jsonrpc": "2.0", "id": identifier, "result": result})
        except Exception as exc:
            code = -32602 if isinstance(exc, (KeyError, ValueError, TypeError)) else -32603
            _send({"jsonrpc": "2.0", "id": request.get("id") if "request" in locals() else None,
                   "error": {"code": code, "message": str(exc)}})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", required=True)
    parser.add_argument("--runtime-id", default="universal-agent-runtime")
    parser.add_argument("--reference-backend", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--dry-run", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.reference_backend:
        backend = ReferenceBackend()
    elif args.workspace:
        parser.error("production execution requires the unified entrypoint: skill-runtime ... runtime-mcp")
    else:
        parser.error("provide --reference-backend for protocol diagnostics; use skill-runtime ... runtime-mcp for production")
    service = RuntimeMcpService(StateDatabase(Path(args.state_root)), backend,
                                runtime_id=args.runtime_id)
    serve_stdio(service)
    return 0


def _session_json(value: BridgeSession):
    return {"id": value.id, "native_id": value.native_id, "host": value.host,
            "thread_id": value.thread_id, "component": value.component, "lineage": value.lineage,
            "status": value.status, "pending_question": value.pending_question}


def _event_json(value: BridgeEvent):
    return {"cursor": value.cursor, "type": value.type, "payload": dict(value.payload),
            "created_at": value.created_at}


def _send(value: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _owner_marker(session_id: str) -> str:
    return f"{OWNER_PREFIX}{os.getpid()}:{session_id}"


def _owner_is_alive(value: str) -> bool:
    if not str(value).startswith(OWNER_PREFIX):
        return False
    try:
        pid = int(str(value)[len(OWNER_PREFIX):].split(":", 1)[0])
        os.kill(pid, 0)
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM
    except (TypeError, ValueError):
        return False


if __name__ == "__main__":
    raise SystemExit(main())
