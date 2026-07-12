from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import threading
import unittest
from pathlib import Path

from runtime.hooks import HookDispatcher
from runtime.services.async_hooks import AsyncHookService
from runtime.state.database import StateDatabase
from runtime.state.leases import LeaseConflict


CORE_ROOT = Path(__file__).resolve().parents[2]


class AsyncHookDispatcherTests(unittest.TestCase):
    def test_async_command_is_persisted_and_not_executed_on_caller_stack(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            marker = root / "marker.txt"
            settings = root / ".claude" / "settings.json"
            settings.parent.mkdir()
            settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{
                "type": "command",
                "command": f"{sys.executable} -c \"from pathlib import Path; Path(r'{marker}').write_text('done')\"",
                "timeout": 10,
                "async": True,
            }]}]}}), encoding="utf-8")
            launched = []
            service = AsyncHookService(StateDatabase(root / "state"))
            dispatcher = HookDispatcher(
                settings, root, async_service=service, async_launcher=launched.append,
            )

            first = dispatcher.fire("Stop", payload={"reason": "complete", "hook_event_id": "event-1"})
            duplicate = dispatcher.fire("Stop", payload={"reason": "complete", "hook_event_id": "event-1"})
            distinct = dispatcher.fire("Stop", payload={"reason": "complete"})
            another = dispatcher.fire("Stop", payload={"reason": "complete"})

            self.assertFalse(marker.exists(), "async hook ran on caller stack")
            self.assertEqual(3, len(launched))
            self.assertEqual(first[0].output["async_run_id"], duplicate[0].output["async_run_id"])
            self.assertNotEqual(distinct[0].output["async_run_id"], another[0].output["async_run_id"])
            request = service.request(first[0].output["async_run_id"])
            self.assertEqual("command", request["handler_type"])
            self.assertEqual(str(root), request["cwd"])
            self.assertEqual("QUEUED", service.get(first[0].output["async_run_id"]).status)

    def test_composition_startup_relaunches_queued_request(self) -> None:
        from runtime.composition import build_runtime_composition

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            state = root / "state"
            service = AsyncHookService(StateDatabase(state))
            run = service.dispatch_request(
                "Stop", event_id="event", correlation_id="session",
                request={
                    "handler_type": "command", "command": "true", "cwd": str(root),
                    "stdin": "{}", "timeout": 10, "env": {},
                }, idempotency_key="recover",
            )
            launched = []

            composition = build_runtime_composition(
                workspace=root, state_root=state, host_name="standalone-openai", model="model",
                codex_env={"OPENAI_API_KEY": "fixture"}, async_hook_launcher=launched.append,
                recover_async_hooks=True,
            )
            try:
                self.assertEqual([run.id], launched)
            finally:
                composition.close()

    def test_worker_process_executes_persisted_request_and_restart_recovers_queue(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            state = root / "state"
            marker = root / "worker.txt"
            service = AsyncHookService(StateDatabase(state))
            run = service.dispatch_request(
                "Stop", event_id="event", correlation_id="session",
                request={
                    "handler_type": "command",
                    "command": f"{sys.executable} -c \"from pathlib import Path; Path(r'{marker}').write_text('worker')\"",
                    "cwd": str(root), "stdin": "{}", "timeout": 10, "env": {},
                },
                idempotency_key="async:worker",
            )

            result = subprocess.run(
                [sys.executable, str(CORE_ROOT / "core_cli.py"),
                 "--root", str(root), "--target-workspace", str(root),
                 "--runtime-state-root", str(state), "--dry-run",
                 "runtime-hook-worker", run.id],
                cwd=str(CORE_ROOT), text=True, capture_output=True, timeout=20,
            )
            completed = AsyncHookService(StateDatabase(state)).get(run.id)
            marker_text = marker.read_text(encoding="utf-8")

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual("SUCCESS", completed.status)
        self.assertEqual(0, completed.result["returncode"])
        self.assertEqual("worker", marker_text)

    def test_unsupported_async_prompt_fails_before_false_queueing(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            settings = root / "settings.json"
            settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{
                "type": "prompt", "prompt": "check", "async": True,
            }]}]}}), encoding="utf-8")
            dispatcher = HookDispatcher(
                settings, root,
                async_service=AsyncHookService(StateDatabase(root / "state")),
                async_launcher=lambda _: None,
            )

            results = dispatcher.fire("Stop")

        self.assertEqual(1, results[0].returncode)
        self.assertIn("unsupported async hook type", results[0].stderr)

    def test_worker_lease_outlives_declared_handler_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = AsyncHookService(StateDatabase(Path(raw_tmp)))
            run = service.dispatch_request(
                "Stop", event_id="event", correlation_id="session",
                request={
                    "handler_type": "command", "command": "true", "cwd": raw_tmp,
                    "stdin": "{}", "timeout": 120, "env": {},
                }, idempotency_key="long-timeout",
            )
            observed = []
            original = service.claim

            def capture(run_id, owner, *, ttl_seconds):
                observed.append(ttl_seconds)
                return original(run_id, owner, ttl_seconds=ttl_seconds)

            service.claim = capture
            completed = service.execute(run.id, owner="worker", ttl_seconds=10)

        self.assertEqual("SUCCESS", completed.status)
        self.assertGreaterEqual(observed[0], 150)

    def test_cancellation_terminates_running_handler_process_and_wins_terminal_race(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            marker = root / "late.txt"
            database = StateDatabase(root / "state")
            service = AsyncHookService(database)
            run = service.dispatch_request(
                "Stop", event_id="event", correlation_id="session",
                request={
                    "handler_type": "command",
                    "argv": [sys.executable, "-c",
                             f"import time; time.sleep(3); open(r'{marker}','w').write('late')"],
                    "cwd": str(root), "stdin": "{}", "timeout": 10, "env": {},
                }, idempotency_key="cancel-running",
            )
            outcome = []
            worker = threading.Thread(
                target=lambda: outcome.append(service.execute(run.id, owner="worker")), daemon=True,
            )
            worker.start()
            deadline = time.time() + 2
            while service.worker_pid(run.id) is None and time.time() < deadline:
                time.sleep(0.01)
            cancelled = AsyncHookService(database).cancel(run.id, reason="controller cancelled")
            worker.join(timeout=5)

            self.assertFalse(worker.is_alive())
            self.assertEqual("CANCELLED", cancelled.status)
            self.assertEqual("CANCELLED", service.get(run.id).status)
            self.assertFalse(marker.exists())

    def test_timeout_terminates_handler_process_group(self) -> None:
        if sys.platform == "win32":
            self.skipTest("process-group fixture uses POSIX child process semantics")
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            marker = root / "child-was-not-killed.txt"
            child_code = f"import time; time.sleep(0.8); open(r'{marker}','w').write('late')"
            parent_code = (
                "import subprocess,sys,time; "
                f"subprocess.Popen([sys.executable,'-c',{child_code!r}]); time.sleep(10)"
            )
            service = AsyncHookService(StateDatabase(root / "state"))
            run = service.dispatch_request(
                "Stop", event_id="event", correlation_id="session",
                request={
                    "handler_type": "command", "argv": [sys.executable, "-c", parent_code],
                    "cwd": str(root), "stdin": "{}", "timeout": 0.1, "env": {},
                }, idempotency_key="timeout-process-group",
            )

            completed = service.execute(run.id, owner="worker")
            time.sleep(1.0)

            self.assertEqual("FAILED", completed.status)
            self.assertEqual(124, completed.result["returncode"])
            self.assertFalse(marker.exists())

    def test_duplicate_worker_claim_is_rejected_without_duplicate_execution(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            service = AsyncHookService(StateDatabase(root / "state"))
            run = service.dispatch_request(
                "Stop", event_id="event", correlation_id="session",
                request={
                    "handler_type": "command", "command": "true", "cwd": str(root),
                    "stdin": "{}", "timeout": 10, "env": {},
                }, idempotency_key="duplicate-worker",
            )

            first = service.claim(run.id, "worker-one", ttl_seconds=10)
            with self.assertRaises(LeaseConflict):
                service.claim(run.id, "worker-two", ttl_seconds=10)
            service.complete(
                run.id, "worker-one", first.fencing_token,
                {"returncode": 0, "stdout": "", "stderr": ""}, status="SUCCESS",
            )

            self.assertEqual("SUCCESS", service.get(run.id).status)
            self.assertEqual(1, service.get(run.id).attempt)

    def test_expired_worker_is_requeued_and_reserved_for_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            service = AsyncHookService(StateDatabase(root / "state"))
            run = service.dispatch_request(
                "Stop", event_id="event", correlation_id="session",
                request={
                    "handler_type": "command", "command": "true", "cwd": str(root),
                    "stdin": "{}", "timeout": 10, "env": {},
                }, idempotency_key="expired-worker",
            )
            service.claim(run.id, "crashed-worker", ttl_seconds=0.01)
            time.sleep(0.03)

            recovered = AsyncHookService(StateDatabase(root / "state")).recover_launches()

            self.assertEqual((run.id,), recovered)
            self.assertEqual("QUEUED", service.get(run.id).status)

    def test_detached_worker_completes_after_launcher_parent_exits(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            state = root / "state"
            marker = root / "detached.txt"
            service = AsyncHookService(StateDatabase(state))
            run = service.dispatch_request(
                "Stop", event_id="event", correlation_id="session",
                request={
                    "handler_type": "command",
                    "argv": [sys.executable, "-c",
                             f"import time; time.sleep(0.2); open(r'{marker}','w').write('done')"],
                    "cwd": str(root), "stdin": "{}", "timeout": 10, "env": {},
                }, idempotency_key="detached-worker",
            )
            process_argv = [
                str(CORE_ROOT / "core_cli.py"), "--root", str(root),
                "--target-workspace", str(root), "--runtime-state-root", str(state),
                "--dry-run", "inspect",
            ]
            launcher_code = (
                "from runtime.universal_cli import _detached_hook_launcher; "
                f"_detached_hook_launcher({process_argv!r})({run.id!r})"
            )

            parent = subprocess.run(
                [sys.executable, "-c", launcher_code], cwd=str(CORE_ROOT),
                text=True, capture_output=True, timeout=10,
            )
            deadline = time.time() + 10
            while service.get(run.id).status not in {"SUCCESS", "FAILED", "CANCELLED"} \
                    and time.time() < deadline:
                time.sleep(0.05)
            completed = service.get(run.id)

            self.assertEqual(0, parent.returncode, parent.stdout + parent.stderr)
            self.assertEqual("SUCCESS", completed.status)
            self.assertEqual("done", marker.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
