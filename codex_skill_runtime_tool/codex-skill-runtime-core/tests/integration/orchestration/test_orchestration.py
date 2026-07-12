from __future__ import annotations

import sys
import tempfile
import unittest
import threading
import time
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.orchestration.goals import GoalService, GoalValidationError
from runtime.orchestration.teams import TeamService
from runtime.orchestration.workflows import WorkflowCycleError, WorkflowService
from runtime.state.database import StateDatabase
from runtime.state.migrations import SCHEMA_VERSION


class OrchestrationTests(unittest.TestCase):
    def test_schema_v3_and_workflow_restart_skip_committed_nodes(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            calls = []
            service = WorkflowService(database, handlers={
                "build": lambda inputs: calls.append("build") or {"artifact": "build.zip"},
                "test": lambda inputs: calls.append("test") or {"passed": True},
                "release": lambda inputs: calls.append("release") or {"released": True},
            })
            run = service.create("release", (
                {"id": "build", "handler": "build"},
                {"id": "test", "handler": "test", "depends_on": ["build"]},
                {"id": "release", "handler": "release", "depends_on": ["test"]},
            ))
            service.step(run.id, max_nodes=1)

            restarted = WorkflowService(StateDatabase(Path(raw_tmp)), handlers=service.handlers)
            completed = restarted.run(run.id)

            self.assertEqual(SCHEMA_VERSION, database.schema_version())
            self.assertTrue({"workflow_runs_v3", "workflow_nodes_v3"}.issubset(database.tables()))
            self.assertEqual("SUCCESS", completed.status)
            self.assertEqual(["build", "test", "release"], calls)
            self.assertEqual("ok", database.integrity_check())

    def test_workflow_cycle_and_required_failure_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = WorkflowService(StateDatabase(Path(raw_tmp)), handlers={
                "fail": lambda inputs: (_ for _ in ()).throw(RuntimeError("boom")),
                "never": lambda inputs: {"ran": True},
            })
            with self.assertRaises(WorkflowCycleError):
                service.create("cycle", (
                    {"id": "a", "handler": "never", "depends_on": ["b"]},
                    {"id": "b", "handler": "never", "depends_on": ["a"]},
                ))
            run = service.create("failure", (
                {"id": "first", "handler": "fail"},
                {"id": "later", "handler": "never", "depends_on": ["first"]},
            ))
            result = service.run(run.id)
            self.assertEqual("FAILED", result.status)
            self.assertEqual("BLOCKED", result.nodes["later"].status)

    def test_workflow_cache_reuses_identical_input_and_invalidates_changes(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            calls = []
            service = WorkflowService(StateDatabase(Path(raw_tmp)), handlers={
                "build": lambda inputs: calls.append(inputs) or {"artifact": "same"},
            })
            first = service.create("first", ({"id": "build", "handler": "build", "cache": True,
                                               "inputs": {"source": "v1"}},))
            second = service.create("second", ({"id": "build", "handler": "build", "cache": True,
                                                 "inputs": {"source": "v1"}},))
            changed = service.create("changed", ({"id": "build", "handler": "build", "cache": True,
                                                   "inputs": {"source": "v2"}},))
            service.run(first.id)
            cached = service.run(second.id)
            service.run(changed.id)

        self.assertEqual(2, len(calls))
        self.assertTrue(cached.nodes["build"].result["_runtime_cache_hit"])

    def test_workflow_honors_bounded_parallelism(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            lock = threading.Lock()
            active = 0
            peak = 0

            def work(inputs):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                time.sleep(0.08)
                with lock:
                    active -= 1
                return {"ok": True}

            service = WorkflowService(StateDatabase(Path(raw_tmp)), handlers={"work": work}, max_parallel=2)
            run = service.create("parallel", tuple({"id": f"n{i}", "handler": "work"} for i in range(4)))
            started = time.monotonic()
            service.run(run.id)
            elapsed = time.monotonic() - started

        self.assertEqual(2, peak)
        self.assertLess(elapsed, 0.28)

    def test_workflow_handler_keeps_dependency_result_input_shape(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            observed = []
            service = WorkflowService(StateDatabase(Path(raw_tmp)), handlers={
                "first": lambda inputs: {"value": 7},
                "second": lambda inputs: observed.append(inputs) or {"done": True},
            })
            run = service.create("shape", (
                {"id": "first", "handler": "first"},
                {"id": "second", "handler": "second", "depends_on": ["first"]},
            ))
            service.run(run.id)
        self.assertEqual({"first": {"value": 7}}, observed[0])

    def test_team_message_handoff_ownership_and_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = TeamService(StateDatabase(Path(raw_tmp)))
            team = service.create("release", lead="lead", members=("lead", "builder", "reviewer"))
            service.assign(team.id, "task-1", "builder")
            first = service.send(team.id, sender="builder", recipient="reviewer", body="review",
                                 idempotency_key="message-1")
            duplicate = service.send(team.id, sender="builder", recipient="reviewer", body="changed",
                                     idempotency_key="message-1")
            handoff = service.handoff(team.id, "task-1", sender="builder", recipient="reviewer",
                                      payload={"artifact": "build.zip"}, idempotency_key="handoff-1")
            service.ack(team.id, first.id, "reviewer")

            current = service.get(team.id)
            acked_by = service.get_message(first.id).acked_by

        self.assertEqual(first.id, duplicate.id)
        self.assertEqual("reviewer", current.ownership["task-1"])
        self.assertEqual("build.zip", handoff.payload["artifact"])
        self.assertIn("reviewer", acked_by)

    def test_goal_requires_verified_evidence_and_enforces_budget(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = GoalService(StateDatabase(Path(raw_tmp)))
            goal = service.create(
                "ship", objective="Ship", conditions=({"id": "tests", "evidence_type": "test"},),
                budget={"turns": 2}, deadline=None, blocker_policy={"mode": "block"},
            )
            with self.assertRaises(GoalValidationError):
                service.complete(goal.id)
            service.progress(goal.id, turns=1)
            service.add_evidence(goal.id, condition_id="tests", evidence_id="e-1", verified=False)
            with self.assertRaises(GoalValidationError):
                service.complete(goal.id)
            service.add_evidence(goal.id, condition_id="tests", evidence_id="e-2", verified=True)
            completed = service.complete(goal.id)
            self.assertEqual("COMPLETED", completed.status)

            over = service.create("over", objective="Over", conditions=(), budget={"turns": 1}, deadline=None,
                                  blocker_policy={})
            service.progress(over.id, turns=2)
            self.assertEqual("FAILED", service.get(over.id).status)

    def test_goal_deadline_and_blocker_policy_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = GoalService(StateDatabase(Path(raw_tmp)))
            expired = service.create("expired", objective="Expired", conditions=(), budget={},
                                     deadline="2026-01-01T00:00:00+00:00", blocker_policy={})
            self.assertEqual("FAILED", service.evaluate(expired.id, now="2026-01-02T00:00:00+00:00").status)
            blocked = service.create("blocked", objective="Blocked", conditions=(), budget={}, deadline=None,
                                     blocker_policy={"mode": "fail"})
            self.assertEqual("FAILED", service.evaluate(blocked.id, blockers=("dependency",)).status)

    def test_team_member_replacement_preserves_owned_work(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = TeamService(StateDatabase(Path(raw_tmp)))
            team = service.create("team", lead="lead", members=("lead", "worker"))
            service.assign(team.id, "task", "worker")
            service.replace_member(team.id, "worker", "replacement")
            current = service.get(team.id)
            service.close(team.id)
        self.assertEqual("replacement", current.ownership["task"])
        self.assertIn("replacement", current.members)
        self.assertNotIn("worker", current.members)

    def test_team_member_offline_failure_and_replacement_survive_restart(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            service = TeamService(StateDatabase(root))
            team = service.create("team", lead="lead", members=("lead", "worker"))
            service.assign(team.id, "task", "worker")
            offline = service.set_member_status(team.id, "worker", "OFFLINE", reason="disconnected")
            with self.assertRaisesRegex(ValueError, "not online"):
                service.assign(team.id, "offline-task", "worker")
            failed = service.set_member_status(team.id, "worker", "FAILED", reason="worker crashed")
            with self.assertRaisesRegex(ValueError, "not online"):
                service.assign(team.id, "other", "worker")
            with self.assertRaisesRegex(ValueError, "not online"):
                service.send(team.id, sender="worker", recipient="lead", body="late",
                             idempotency_key="late")

            restarted = TeamService(StateDatabase(root))
            self.assertEqual("FAILED", restarted.get(team.id).member_status["worker"])
            replacement = restarted.replace_member(team.id, "worker", "replacement")

        self.assertEqual("OFFLINE", offline.member_status["worker"])
        self.assertEqual("FAILED", failed.member_status["worker"])
        self.assertEqual("ONLINE", replacement.member_status["replacement"])
        self.assertEqual("replacement", replacement.ownership["task"])

    def test_parallel_workflow_cancel_wins_against_late_node_completion(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            started = threading.Barrier(3)
            release = threading.Event()

            def work(inputs):
                started.wait(timeout=2)
                release.wait(timeout=2)
                return {"late": True}

            service = WorkflowService(
                StateDatabase(root), handlers={"work": work}, max_parallel=2,
            )
            run = service.create("cancel", (
                {"id": "a", "handler": "work"}, {"id": "b", "handler": "work"},
            ))
            result = []
            worker = threading.Thread(target=lambda: result.append(service.step(run.id, max_nodes=2)))
            worker.start()
            started.wait(timeout=2)
            cancelled = service.cancel(run.id, reason="user")
            release.set()
            worker.join(timeout=3)

            current = service.get(run.id)

        self.assertFalse(worker.is_alive())
        self.assertEqual("CANCELLED", cancelled.status)
        self.assertEqual("CANCELLED", current.status)
        self.assertEqual({"CANCELLED"}, {item.status for item in current.nodes.values()})
        self.assertEqual("CANCELLED", result[0].status)


if __name__ == "__main__":
    unittest.main()
