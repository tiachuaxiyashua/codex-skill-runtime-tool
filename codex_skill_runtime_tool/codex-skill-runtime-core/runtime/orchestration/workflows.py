from __future__ import annotations

import hashlib
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Tuple

from runtime.state.database import StateDatabase
from runtime.state.leases import LeaseConflict, LeaseManager


class WorkflowCycleError(ValueError):
    pass


@dataclass(frozen=True)
class WorkflowNodeState:
    id: str
    status: str
    result: Mapping[str, Any]
    error: str = ""


@dataclass(frozen=True)
class WorkflowRun:
    id: str
    name: str
    status: str
    graph: Tuple[Mapping[str, Any], ...]
    nodes: Mapping[str, WorkflowNodeState]


class WorkflowService:
    def __init__(self, database: StateDatabase, *, handlers: Mapping[str, Any], max_parallel: int = 1) -> None:
        if max_parallel < 1:
            raise ValueError("max_parallel must be positive")
        self.database = database
        self.database.initialize()
        self.handlers = dict(handlers)
        self.max_parallel = max_parallel
        self.leases = LeaseManager(database)

    def create(self, name: str, graph) -> WorkflowRun:
        nodes = tuple(dict(item) for item in graph)
        _validate_graph(nodes)
        run_id = str(uuid.uuid4())
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute("INSERT INTO workflow_runs_v3 VALUES(?,?,?,?,?,?)",
                               (run_id, name, "RUNNING", _json(nodes), now, now))
            connection.executemany(
                "INSERT INTO workflow_nodes_v3 VALUES(?,?,?,?,?,?,?)",
                ((run_id, item["id"], "PENDING", None, None, None, now) for item in nodes),
            )
        return self.get(run_id)

    def get(self, run_id: str) -> WorkflowRun:
        with self.database.transaction() as connection:
            run = connection.execute("SELECT * FROM workflow_runs_v3 WHERE id=?", (run_id,)).fetchone()
            rows = connection.execute("SELECT * FROM workflow_nodes_v3 WHERE run_id=?", (run_id,)).fetchall()
        if run is None:
            raise KeyError(run_id)
        states = {row["node_id"]: WorkflowNodeState(row["node_id"], row["status"],
                  json.loads(row["result_json"]) if row["result_json"] else {}, row["error"] or "") for row in rows}
        return WorkflowRun(run_id, run["name"], run["status"], tuple(json.loads(run["graph_json"])), states)

    def step(self, run_id: str, *, max_nodes: int = 1) -> WorkflowRun:
        run = self.get(run_id)
        if run.status != "RUNNING":
            return run
        ready = []
        for node in sorted(run.graph, key=lambda item: item["id"]):
            current = run.nodes[node["id"]]
            if current.status != "PENDING":
                continue
            dependencies = tuple(node.get("depends_on", ()))
            dependency_states = [run.nodes[item].status for item in dependencies]
            if any(status in {"FAILED", "BLOCKED", "CANCELLED"} for status in dependency_states):
                self._set_node(run_id, node["id"], "BLOCKED", {}, "dependency failed")
                run = self.get(run_id)
                continue
            if not all(status == "SUCCESS" for status in dependency_states):
                continue
            inputs = {item: run.nodes[item].result for item in dependencies}
            static_inputs = dict(node.get("inputs", {}))
            handler_inputs = dict(inputs)
            if static_inputs:
                handler_inputs["_runtime_inputs"] = static_inputs
            digest = _input_hash(node, inputs, static_inputs)
            cached = self._cached_result(digest) if node.get("cache") else None
            if cached is not None:
                self._set_node(run_id, node["id"], "SUCCESS",
                               {**cached, "_runtime_cache_hit": True}, "", digest)
                run = self.get(run_id)
                continue
            ready.append((node, handler_inputs, digest, bool(node.get("cache"))))
            if len(ready) >= max_nodes:
                break
        if ready:
            results = self._execute_ready(ready)
            for node, digest, result, error in results:
                self._set_node(run_id, node["id"], "FAILED" if error else "SUCCESS",
                               result, error, digest)
        run = self.get(run_id)
        if run.status != "RUNNING":
            return run
        states = [item.status for item in run.nodes.values()]
        status = "RUNNING"
        if all(item == "SUCCESS" for item in states):
            status = "SUCCESS"
        elif any(item == "FAILED" for item in states) and not any(item == "PENDING" for item in states):
            status = "FAILED"
        elif any(item == "FAILED" for item in states):
            # Mark all transitively blocked nodes on the next sweep before closing.
            return self.step(run_id, max_nodes=max(1, len(run.graph)))
        if status != run.status:
            with self.database.transaction(write=True) as connection:
                connection.execute("UPDATE workflow_runs_v3 SET status=?,updated_at=? WHERE id=?",
                                   (status, _now(), run_id))
        return self.get(run_id)

    def run(self, run_id: str) -> WorkflowRun:
        while self.get(run_id).status == "RUNNING":
            before = self.get(run_id)
            after = self.step(run_id, max_nodes=max(1, len(before.graph)))
            if after.status == "RUNNING" and after.nodes == before.nodes:
                raise RuntimeError("workflow made no progress")
        return self.get(run_id)

    def cancel(self, run_id: str, *, reason: str = "cancelled") -> WorkflowRun:
        with self.database.transaction(write=True) as connection:
            changed = connection.execute(
                "UPDATE workflow_runs_v3 SET status='CANCELLED',updated_at=? "
                "WHERE id=? AND status='RUNNING'", (_now(), run_id),
            ).rowcount
            if changed:
                connection.execute(
                    "UPDATE workflow_nodes_v3 SET status='CANCELLED',error=?,updated_at=? "
                    "WHERE run_id=? AND status='PENDING'", (reason, _now(), run_id),
                )
        return self.get(run_id)

    def _set_node(self, run_id, node_id, status, result, error, input_hash=None):
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE workflow_nodes_v3 SET status=?,result_json=?,error=?,input_hash=?,updated_at=? "
                "WHERE run_id=? AND node_id=? AND status='PENDING' AND EXISTS("
                "SELECT 1 FROM workflow_runs_v3 WHERE id=? AND status='RUNNING')",
                (status, _json(result), error, input_hash, _now(), run_id, node_id, run_id),
            )

    def _execute_ready(self, ready):
        def invoke(item):
            node, inputs, digest, cache_enabled = item
            lease = None
            owner = f"workflow-cache:{uuid.uuid4().hex}"
            if cache_enabled:
                cached = self._cached_result(digest)
                if cached is not None:
                    return node, digest, {**cached, "_runtime_cache_hit": True}, ""
                try:
                    lease = self.leases.claim(
                        f"workflow-cache:{digest}", owner, ttl_seconds=60.0,
                    )
                except LeaseConflict:
                    deadline = time.monotonic() + 30.0
                    while time.monotonic() < deadline:
                        cached = self._cached_result(digest)
                        if cached is not None:
                            return node, digest, {**cached, "_runtime_cache_hit": True}, ""
                        time.sleep(0.01)
                    return node, digest, {}, "workflow cache owner did not publish before timeout"
            try:
                handler = self.handlers[node["handler"]]
                result = dict(handler(inputs) or {})
                if cache_enabled:
                    self._publish_cache(digest, result)
                return node, digest, result, ""
            except Exception as exc:
                return node, digest, {}, f"{type(exc).__name__}: {exc}"
            finally:
                if lease is not None:
                    try:
                        self.leases.release(lease.resource, owner, lease.fencing_token)
                    except (KeyError, LeaseConflict):
                        pass

        workers = min(self.max_parallel, len(ready))
        if workers == 1:
            return [invoke(item) for item in ready]
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="runtime-workflow") as pool:
            return list(pool.map(invoke, ready))

    def _cached_result(self, digest: str):
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT result_json FROM workflow_cache_v11 WHERE input_hash=?", (digest,),
            ).fetchone()
            if row is not None:
                value = json.loads(row["result_json"])
                value.pop("_runtime_cache_hit", None)
                return value
            row = connection.execute(
                "SELECT result_json FROM workflow_nodes_v3 "
                "WHERE input_hash=? AND status='SUCCESS' ORDER BY updated_at DESC LIMIT 1",
                (digest,),
            ).fetchone()
        if row is None or not row["result_json"]:
            return None
        value = json.loads(row["result_json"])
        value.pop("_runtime_cache_hit", None)
        return value

    def _publish_cache(self, digest: str, result: Mapping[str, Any]) -> None:
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO workflow_cache_v11 VALUES(?,?,?,?) "
                "ON CONFLICT(input_hash) DO UPDATE SET result_json=excluded.result_json,updated_at=excluded.updated_at",
                (digest, _json(result), now, now),
            )


def _validate_graph(nodes):
    by_id = {item["id"]: item for item in nodes}
    if len(by_id) != len(nodes):
        raise ValueError("duplicate workflow node id")
    for item in nodes:
        missing = set(item.get("depends_on", ())) - set(by_id)
        if missing:
            raise ValueError(f"missing workflow dependencies: {sorted(missing)}")
    visiting, visited = set(), set()
    def visit(node_id):
        if node_id in visiting:
            raise WorkflowCycleError(f"workflow cycle at {node_id}")
        if node_id in visited:
            return
        visiting.add(node_id)
        for dependency in by_id[node_id].get("depends_on", ()):
            visit(dependency)
        visiting.remove(node_id)
        visited.add(node_id)
    for node_id in sorted(by_id):
        visit(node_id)


def _input_hash(node, inputs, static_inputs):
    value = {
        "handler": node["handler"], "dependencies": inputs, "inputs": static_inputs,
        "cache_key": node.get("cache_key"),
    }
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _json(value): return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
def _now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
