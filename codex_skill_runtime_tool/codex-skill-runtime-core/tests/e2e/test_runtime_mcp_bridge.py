from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.services.runtime_mcp_server import (
    BackendResult,
    CodexSkillRuntimeBackend,
    RoutingLoopError,
    RuntimeMcpService,
)
from runtime.state.database import StateDatabase
from runtime.state.leases import LeaseConflict


class FixtureBackend:
    def __init__(self):
        self.calls = []
        self.cancelled = []

    def discover(self):
        return ({"name": "claude-fixture", "formats": ["claude", "codex"]},)

    def compatibility(self, component):
        return {"component": component, "status": "SUPPORTED"}

    def start(self, component, prompt, context):
        self.calls.append(("start", component, prompt, context))
        return BackendResult("native-1", "WAITING_USER", question="Choose release channel?",
                             events=({"type": "progress", "message": "prepared"},))

    def continue_session(self, native_id, prompt, context):
        self.calls.append(("continue", native_id, prompt, context))
        return BackendResult(native_id, "SUCCESS", output="continued")

    def answer(self, native_id, answer, context):
        self.calls.append(("answer", native_id, answer, context))
        return BackendResult(native_id, "SUCCESS", output=f"released:{answer}",
                             artifacts=({"id": "report", "path": "report.txt"},))

    def cancel(self, native_id):
        self.cancelled.append(native_id)

    def artifacts(self, native_id):
        return ({"id": "report", "path": "report.txt"},)


class RuntimeMcpBridgeTests(unittest.TestCase):
    def test_concurrent_runtime_mcp_processes_initialize_shared_state(self) -> None:
        fixture = CORE_ROOT / "tests" / "fixtures" / "claude" / "2.1.177"
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            gate = root / "start"
            launcher = (
                "import runpy,sys,time; from pathlib import Path; "
                "gate=Path(sys.argv[1]); "
                "exec('while not gate.exists():\\n time.sleep(0.001)'); "
                "sys.argv=sys.argv[2:]; runpy.run_path(sys.argv[0],run_name='__main__')"
            )
            command = [
                sys.executable,
                "-c", launcher, str(gate),
                str(CORE_ROOT / "core_cli.py"),
                "--root", str(CORE_ROOT),
                "--target-workspace", str(root),
                "--runtime-state-root", str(root / "state"),
                "--skill-repo", str(fixture),
                "--dry-run",
                "runtime-mcp",
            ]
            processes = [
                subprocess.Popen(
                    command,
                    cwd=str(CORE_ROOT),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for _ in range(8)
            ]
            request = json.dumps({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-11-25"},
            }) + "\n"
            for process in processes:
                process.stdin.write(request)
                process.stdin.flush()
            gate.touch()

            results = []
            for process in processes:
                line = process.stdout.readline()
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=5)
                results.append((line.strip(), process.stderr.read()))
                process.stdin.close()
                process.stdout.close()
                process.stderr.close()

        self.assertTrue(all(line for line, _ in results), results)
        responses = [json.loads(line) for line, _ in results]
        self.assertTrue(all(item.get("result", {}).get("protocolVersion") == "2025-11-25"
                            for item in responses), results)

    def test_codex_and_claude_bundles_call_same_runtime_mcp_contract(self) -> None:
        project = CORE_ROOT.parent
        configs = (
            project / "integrations/codex-runtime-plugin/universal-runtime/.mcp.json",
            project / "integrations/claude-runtime-plugin/universal-runtime/.mcp.json",
        )
        with tempfile.TemporaryDirectory() as raw_tmp:
            for config_path in configs:
                config = json.loads(config_path.read_text(encoding="utf-8"))
                server = config["mcpServers"]["universal-runtime"]
                replacements = {
                    "${SKILL_RUNTIME_STATE_ROOT}": raw_tmp,
                    "${SKILL_RUNTIME_WORKSPACE}": str(CORE_ROOT),
                    "${SKILL_RUNTIME_SKILL_REPOS}": str(CORE_ROOT / "tests/fixtures/claude/2.1.177"),
                }
                env = {**__import__("os").environ, **{
                    key: _replace_env(value, replacements)
                    for key, value in server.get("env", {}).items()
                }}
                arguments = [_replace_env(value, replacements) for value in server["args"]]
                command = ([sys.executable, str(CORE_ROOT / "core_cli.py"), *arguments]
                           if server["command"] == "skill-runtime" else [server["command"], *arguments])
                process = subprocess.Popen(command, cwd=str(CORE_ROOT), env=env, stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, text=True)
                try:
                    for payload in (
                        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                         "params": {"protocolVersion": "2025-11-25"}},
                        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                         "params": {"name": "runtime_discover", "arguments": {}}},
                    ):
                        process.stdin.write(json.dumps(payload) + "\n")
                        process.stdin.flush()
                        response = json.loads(process.stdout.readline())
                    names = {item["name"] for item in response["result"]["structuredContent"]["components"]}
                    self.assertIn("hybrid", names)
                finally:
                    process.terminate()
                    process.wait(timeout=3)
                    process.stdin.close()
                    process.stdout.close()

    def test_question_progress_answer_result_round_trip_keeps_host_thread(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            backend = FixtureBackend()
            service = RuntimeMcpService(StateDatabase(Path(raw_tmp)), backend, runtime_id="runtime-a")
            started = service.start(
                component="claude-fixture", prompt="release", host="codex", thread_id="thread-1",
                lineage=("codex",),
            )
            first_events = service.events(started.id, after_cursor=0, limit=100)
            answered = service.answer(started.id, "stable")
            all_events = service.events(started.id, after_cursor=0, limit=100)

        self.assertEqual("WAITING_USER", started.status)
        self.assertEqual(started.id, backend.calls[0][3]["bridge_session_id"])
        self.assertEqual("Choose release channel?", started.pending_question)
        self.assertEqual(("progress", "question"), tuple(item.type for item in first_events.items))
        self.assertEqual("SUCCESS", answered.status)
        self.assertEqual("thread-1", answered.thread_id)
        self.assertEqual(("progress", "question", "answer", "artifact", "result"),
                         tuple(item.type for item in all_events.items))
        self.assertEqual("released:stable", all_events.items[-1].payload["output"])

    def test_continue_cancel_and_duplicate_terminal_are_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            backend = FixtureBackend()
            service = RuntimeMcpService(StateDatabase(Path(raw_tmp)), backend, runtime_id="runtime-a")
            started = service.start(component="claude-fixture", prompt="wait", host="claude",
                                    thread_id="session-1", lineage=())
            completed = service.continue_session(started.id, "continue")
            cancelled = service.cancel(started.id)
            terminal_count = sum(event.type == "result" for event in service.events(started.id).items)

        self.assertEqual("SUCCESS", completed.status)
        self.assertEqual("SUCCESS", cancelled.status)
        self.assertEqual([], backend.cancelled)
        self.assertEqual(1, terminal_count)

    def test_cancel_commits_terminal_even_when_backend_notification_fails(self) -> None:
        class BrokenCancelBackend(FixtureBackend):
            def cancel(self, native_id):
                raise RuntimeError("cancel transport failed")

        with tempfile.TemporaryDirectory() as raw_tmp:
            service = RuntimeMcpService(StateDatabase(Path(raw_tmp)), BrokenCancelBackend(),
                                        runtime_id="runtime-a")
            started = service.start(component="claude-fixture", prompt="wait", host="codex",
                                    thread_id="thread", lineage=())
            cancelled = service.cancel(started.id)
            persisted = service.get(started.id)
            events = service.events(started.id).items

        self.assertEqual("CANCELLED", cancelled.status)
        self.assertEqual("CANCELLED", persisted.status)
        self.assertEqual(1, sum(item.type == "result" for item in events))
        self.assertEqual(1, sum(item.type == "cancel_notification_failed" for item in events))

    def test_background_start_returns_running_then_persists_terminal(self) -> None:
        release = threading.Event()

        class SlowBackend(FixtureBackend):
            def start(self, component, prompt, context):
                release.wait(timeout=2)
                return BackendResult("native-slow", "SUCCESS", output="background done")

        with tempfile.TemporaryDirectory() as raw_tmp:
            service = RuntimeMcpService(StateDatabase(Path(raw_tmp)), SlowBackend(), runtime_id="runtime-a")
            started = service.start(component="slow", prompt="run", host="codex", thread_id="thread",
                                    lineage=(), background=True)
            self.assertEqual("RUNNING", started.status)
            release.set()
            deadline = time.time() + 2
            while service.get(started.id).status == "RUNNING" and time.time() < deadline:
                time.sleep(0.01)
            completed = service.get(started.id)
            events = service.events(started.id).items
            self.assertTrue(service.wait_background(started.id, timeout=2))

        self.assertEqual("SUCCESS", completed.status)
        self.assertEqual("native-slow", completed.native_id)
        self.assertEqual("background done", events[-1].payload["output"])

    def test_worker_terminal_commit_releases_lease_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = RuntimeMcpService(
                StateDatabase(Path(raw_tmp)), FixtureBackend(), runtime_id="runtime-a",
                background_launcher=lambda session_id: None,
            )
            started = service.start(
                component="fixture", prompt="run", host="codex", thread_id="thread",
                lineage=(), background=True,
            )
            lease = service.claim_operation(started.id, "worker-a")
            service.commit_worker_result(
                started.id, "worker-a", lease.fencing_token,
                BackendResult("native-worker", "SUCCESS", output="done"),
            )

            with self.assertRaises(KeyError):
                service.leases.get(f"runtime-bridge:{started.id}")
            self.assertEqual("DONE", service.operation(started.id)["status"])
            self.assertEqual("SUCCESS", service.get(started.id).status)

    def test_cancel_wins_against_late_background_completion(self) -> None:
        release = threading.Event()

        class CancellableBackend(FixtureBackend):
            def start(self, component, prompt, context):
                release.wait(timeout=2)
                return BackendResult("native-late", "SUCCESS", output="too late",
                                     events=({"type": "progress", "message": "late"},),
                                     artifacts=({"id": "late"},))

        with tempfile.TemporaryDirectory() as raw_tmp:
            backend = CancellableBackend()
            service = RuntimeMcpService(StateDatabase(Path(raw_tmp)), backend, runtime_id="runtime-a")
            started = service.start(component="slow", prompt="run", host="codex", thread_id="thread",
                                    lineage=(), background=True)
            cancelled = service.cancel(started.id)
            release.set()
            deadline = time.time() + 2
            while service.operation(started.id)["status"] != "DONE" and time.time() < deadline:
                time.sleep(0.01)
            self.assertTrue(service.wait_background(started.id, timeout=2))
            events = service.events(started.id).items

        self.assertEqual("CANCELLED", cancelled.status)
        self.assertEqual(1, sum(item.type == "result" for item in events))
        self.assertEqual("result", events[-1].type)
        self.assertEqual("CANCELLED", events[-1].payload["status"])
        self.assertFalse(any(item.type in {"progress", "artifact"} for item in events))

    def test_restart_fails_orphaned_background_session_once(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            database.initialize()
            with database.transaction(write=True) as connection:
                connection.execute(
                    "INSERT INTO runtime_bridge_sessions_v5 VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ("orphan", "native-orphan", "codex", "thread", "slow", '["runtime-a"]',
                     "RUNNING", None, "2026-07-11T00:00:00+00:00", "2026-07-11T00:00:00+00:00"),
                )

            restarted = RuntimeMcpService(StateDatabase(root), FixtureBackend(), runtime_id="runtime-a")
            recovered = restarted.get("orphan")
            events = restarted.events("orphan").items
            RuntimeMcpService(StateDatabase(root), FixtureBackend(), runtime_id="runtime-a")
            events_after_second_restart = restarted.events("orphan").items

        self.assertEqual("FAILED", recovered.status)
        self.assertEqual(1, len(events))
        self.assertEqual("result", events[0].type)
        self.assertEqual("runtime_bridge_worker_lost", events[0].payload["error"])
        self.assertEqual(1, len(events_after_second_restart))

    def test_second_service_does_not_fail_live_background_owner(self) -> None:
        release = threading.Event()

        class SlowBackend(FixtureBackend):
            def start(self, component, prompt, context):
                release.wait(timeout=2)
                return BackendResult("native-live", "SUCCESS", output="done")

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            first = RuntimeMcpService(StateDatabase(root), SlowBackend(), runtime_id="runtime-a")
            started = first.start(component="slow", prompt="run", host="codex", thread_id="thread",
                                  lineage=(), background=True)
            deadline = time.time() + 2
            while first.operation(started.id)["status"] == "QUEUED" and time.time() < deadline:
                time.sleep(0.01)
            RuntimeMcpService(StateDatabase(root), FixtureBackend(), runtime_id="runtime-b")
            still_running = first.get(started.id)
            release.set()
            deadline = time.time() + 2
            while first.get(started.id).status == "RUNNING" and time.time() < deadline:
                time.sleep(0.01)
            completed = first.get(started.id)
            self.assertTrue(first.wait_background(started.id, timeout=2))

        self.assertEqual("RUNNING", still_running.status)
        self.assertEqual("SUCCESS", completed.status)

    def test_durable_background_operation_is_replayed_after_expired_owner(self) -> None:
        launched = []
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            first = RuntimeMcpService(
                StateDatabase(root), FixtureBackend(), runtime_id="runtime-a",
                background_launcher=launched.append, recover_background=False,
            )
            started = first.start(component="claude-fixture", prompt="durable", host="codex",
                                  thread_id="thread", lineage=(), background=True)
            operation = first.operation(started.id)
            self.assertEqual([started.id], launched)
            self.assertEqual("QUEUED", operation["status"])
            self.assertEqual("durable", operation["request"]["prompt"])

            restarted_launches = []
            RuntimeMcpService(
                StateDatabase(root), FixtureBackend(), runtime_id="runtime-a",
                background_launcher=restarted_launches.append,
            )

        self.assertEqual([started.id], restarted_launches)

    def test_worker_claim_is_fenced_and_only_current_owner_can_commit(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            service = RuntimeMcpService(
                StateDatabase(root), FixtureBackend(), runtime_id="runtime-a",
                background_launcher=lambda _: None, recover_background=False,
            )
            started = service.start(component="claude-fixture", prompt="run", host="codex",
                                    thread_id="thread", lineage=(), background=True)
            first = service.claim_operation(started.id, "worker-a", ttl_seconds=30)
            with self.assertRaises(LeaseConflict):
                service.claim_operation(started.id, "worker-b", ttl_seconds=30)
            with service.database.transaction(write=True) as connection:
                connection.execute(
                    "UPDATE leases SET expires_at=0 WHERE resource=?",
                    (f"runtime-bridge:{started.id}",),
                )
            second = service.claim_operation(started.id, "worker-b", ttl_seconds=30)

            with self.assertRaises(LeaseConflict):
                service.commit_worker_result(
                    started.id, "worker-a", first.fencing_token,
                    BackendResult("stale", "SUCCESS", output="stale"),
                )
            service.commit_worker_result(
                started.id, "worker-b", second.fencing_token,
                BackendResult("current", "SUCCESS", output="current"),
            )
            events = service.events(started.id).items
            final_status = service.get(started.id).status

        self.assertGreater(second.fencing_token, first.fencing_token)
        self.assertEqual("SUCCESS", final_status)
        self.assertEqual(1, sum(item.type == "result" for item in events))
        self.assertEqual("current", events[-1].payload["output"])

    def test_worker_process_observes_cancellation_committed_by_another_service(self) -> None:
        started_work = threading.Event()
        cancelled_work = threading.Event()

        class WorkerBackend(FixtureBackend):
            def start(self, component, prompt, context):
                started_work.set()
                cancelled_work.wait(timeout=3)
                return BackendResult("worker-native", "CANCELLED")

            def cancel(self, native_id):
                super().cancel(native_id)
                cancelled_work.set()

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            worker_backend = WorkerBackend()
            worker = RuntimeMcpService(
                StateDatabase(root), worker_backend, runtime_id="runtime-a", lease_ttl_seconds=0.3,
            )
            started = worker.start(component="slow", prompt="run", host="codex", thread_id="thread",
                                   lineage=(), background=True)
            self.assertTrue(started_work.wait(timeout=1))

            controller = RuntimeMcpService(
                StateDatabase(root), FixtureBackend(), runtime_id="runtime-a",
                recover_background=False, lease_ttl_seconds=0.3,
            )
            cancelled = controller.cancel(started.id)
            self.assertTrue(cancelled_work.wait(timeout=1))
            deadline = time.time() + 2
            while worker.operation(started.id)["status"] != "DONE" and time.time() < deadline:
                time.sleep(0.01)
            self.assertTrue(worker.wait_background(started.id, timeout=2))
            events = worker.events(started.id).items

        self.assertEqual("CANCELLED", cancelled.status)
        self.assertIn(started.id, worker_backend.cancelled)
        self.assertEqual(1, sum(item.type == "result" for item in events))
        self.assertEqual("CANCELLED", events[-1].payload["status"])

    def test_direct_indirect_and_depth_lineage_fail_before_backend(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            backend = FixtureBackend()
            service = RuntimeMcpService(StateDatabase(Path(raw_tmp)), backend, runtime_id="runtime-a",
                                        max_lineage_depth=4)
            for lineage in (("runtime-a",), ("x", "runtime-a", "y"), ("a", "b", "c", "d")):
                with self.assertRaises(RoutingLoopError):
                    service.start(component="x", prompt="x", host="codex", thread_id="t", lineage=lineage)
        self.assertEqual([], backend.calls)

    def test_standard_mcp_stdio_exposes_all_runtime_tools(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            process = subprocess.Popen(
                [sys.executable, "-m", "runtime.services.runtime_mcp_server", "--state-root", raw_tmp,
                 "--reference-backend"], cwd=str(CORE_ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                text=True,
            )
            try:
                def request(identifier, method, params):
                    process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": identifier,
                                                    "method": method, "params": params}) + "\n")
                    process.stdin.flush()
                    return json.loads(process.stdout.readline())

                initialized = request(1, "initialize", {"protocolVersion": "2025-11-25"})
                tools = request(2, "tools/list", {})
                unknown = request(3, "tools/call", {"name": "unknown", "arguments": {}})
            finally:
                process.terminate()
                process.wait(timeout=3)
                process.stdin.close()
                process.stdout.close()

        self.assertEqual("2025-11-25", initialized["result"]["protocolVersion"])
        names = {item["name"] for item in tools["result"]["tools"]}
        self.assertEqual({
            "runtime_discover", "runtime_compatibility", "runtime_start", "runtime_continue",
            "runtime_answer", "runtime_events", "runtime_cancel", "runtime_artifacts",
        }, names)
        self.assertEqual(-32602, unknown["error"]["code"])

    def test_module_entrypoint_rejects_legacy_workspace_production_path(self) -> None:
        process = subprocess.run(
            [sys.executable, "-m", "runtime.services.runtime_mcp_server", "--state-root", "/tmp/state",
             "--workspace", str(CORE_ROOT), "--dry-run"],
            cwd=str(CORE_ROOT), text=True, capture_output=True,
        )

        self.assertNotEqual(0, process.returncode)
        self.assertIn("skill-runtime ... runtime-mcp", process.stderr)

    def test_production_stdio_backend_runs_claude_skill_in_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            process = subprocess.Popen(
                [sys.executable, str(CORE_ROOT / "core_cli.py"), "--runtime-state-root", raw_tmp,
                 "--root", str(CORE_ROOT), "--target-workspace", str(CORE_ROOT), "--skill-repo",
                 str(CORE_ROOT / "tests/fixtures/claude/2.1.177"), "--dry-run", "runtime-mcp"],
                cwd=str(CORE_ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            )
            try:
                calls = (
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                        "name": "runtime_start", "arguments": {"component": "hybrid", "prompt": "run",
                        "host": "codex", "thread_id": "thread", "lineage": ["codex"]}}},
                )
                for call in calls:
                    process.stdin.write(json.dumps(call) + "\n")
                    process.stdin.flush()
                    response = json.loads(process.stdout.readline())
            finally:
                process.terminate()
                process.wait(timeout=3)
                process.stdin.close()
                process.stdout.close()

        value = response["result"]["structuredContent"]
        self.assertEqual("SUCCESS", value["status"])
        self.assertEqual("codex", value["host"])
        self.assertEqual("thread", value["thread_id"])

    def test_detached_worker_completes_after_stdio_server_exits(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            state_root = Path(raw_tmp) / "state"
            process = subprocess.Popen(
                [sys.executable, str(CORE_ROOT / "core_cli.py"),
                 "--root", str(CORE_ROOT), "--target-workspace", str(CORE_ROOT),
                 "--runtime-state-root", str(state_root), "--skill-repo",
                 str(CORE_ROOT / "tests/fixtures/claude/2.1.177"), "--dry-run", "runtime-mcp"],
                cwd=str(CORE_ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            )
            try:
                call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                    "name": "runtime_start", "arguments": {
                        "component": "hybrid", "prompt": "run", "host": "codex",
                        "thread_id": "thread", "lineage": ["codex"], "background": True,
                    }}}
                process.stdin.write(json.dumps(call) + "\n")
                process.stdin.flush()
                response = json.loads(process.stdout.readline())
                session_id = response["result"]["structuredContent"]["id"]
            finally:
                process.terminate()
                process.wait(timeout=3)
                process.stdin.close()
                process.stdout.close()

            database = StateDatabase(state_root)
            deadline = time.time() + 10
            status = "RUNNING"
            while status == "RUNNING" and time.time() < deadline:
                with database.transaction() as connection:
                    status = connection.execute(
                        "SELECT status FROM runtime_bridge_sessions_v5 WHERE id=?", (session_id,),
                    ).fetchone()[0]
                if status == "RUNNING":
                    time.sleep(0.05)
            with database.transaction() as connection:
                terminal_count = connection.execute(
                    "SELECT COUNT(*) FROM runtime_bridge_events_v5 WHERE session_id=? AND type='result'",
                    (session_id,),
                ).fetchone()[0]
                attempt = connection.execute(
                    "SELECT attempt FROM runtime_bridge_operations_v6 WHERE session_id=?", (session_id,),
                ).fetchone()[0]

        self.assertEqual("SUCCESS", status)
        self.assertEqual(1, terminal_count)
        self.assertEqual(1, attempt)

    def test_production_backend_projects_existing_runtime_result(self) -> None:
        class Session:
            id = "runtime-session"
            dir = Path("/tmp/runtime-session")
            repository = type("Repository", (), {
                "list_events": lambda self, session_id: [
                    {"type": "tool.finish", "message": "done", "payload": {"tool": "read"}},
                ]
            })()

            def path(self, name):
                return self.dir / name

        class Primary:
            last_message = "completed"

        result = type("Result", (), {"session": Session(), "primary": Primary(), "exit_code": 0})()

        class Runtime:
            def __init__(self):
                self.bridge_starts = []
                self.cancelled = []

            def inspect(self):
                return {"skills": ["claude-fixture"], "skill_listings": [
                    {"name": "claude-fixture", "description": "fixture"},
                ]}

            def run_skill(self, component, prompt): return result
            def run_skill_bridge(self, component, prompt, bridge_session_id):
                self.bridge_starts.append((component, prompt, bridge_session_id))
                return result
            def resume_session(self, native_id, prompt): return result
            def answer_question(self, native_id, answer): return result
            def cancel_session(self, native_id):
                self.cancelled.append(native_id)
                return True

        runtime = Runtime()
        backend = CodexSkillRuntimeBackend(runtime)
        self.assertEqual("claude-fixture", backend.discover()[0]["name"])
        self.assertEqual("SUPPORTED", backend.compatibility("claude-fixture")["status"])
        projected = backend.start("claude-fixture", "run", {"bridge_session_id": "bridge-1"})
        backend.cancel("bridge-1")
        self.assertEqual("SUCCESS", projected.status)
        self.assertEqual("completed", projected.output)
        self.assertEqual("progress", projected.events[0]["type"])
        self.assertEqual([("claude-fixture", "run", "bridge-1")], runtime.bridge_starts)
        self.assertEqual(["bridge-1"], runtime.cancelled)


if __name__ == "__main__":
    unittest.main()


def _replace_env(value, replacements):
    for source, target in replacements.items():
        value = value.replace(source, target)
    return value
