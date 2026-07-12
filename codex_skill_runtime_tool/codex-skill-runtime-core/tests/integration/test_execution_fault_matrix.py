from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.outcomes.model import OutcomeStatus
from runtime.composition import build_runtime_composition
from runtime.services.execution_outcomes import (
    ExecutionBoundary,
    ExecutionCancelled,
    OutcomeSurfaceService,
)
from runtime.state.database import StateDatabase


LAYERS = ("provider", "tool", "hook", "agent", "workflow", "mcp", "monitor")


class ExecutionFaultMatrixTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.database = StateDatabase(Path(self._tmp.name))
        self.boundary = ExecutionBoundary(self.database)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_timeout_cancel_and_unknown_exception_close_every_layer(self) -> None:
        faults = (
            (TimeoutError("deadline"), OutcomeStatus.FAILED, "TimeoutError"),
            (ExecutionCancelled("user stopped"), OutcomeStatus.CANCELLED, "ExecutionCancelled"),
            (LookupError("unexpected"), OutcomeStatus.FAILED, "LookupError"),
        )
        for layer in LAYERS:
            for index, (fault, status, cause_type) in enumerate(faults):
                with self.subTest(layer=layer, fault=cause_type):
                    result = self.boundary.execute(
                        session_id=f"{layer}-{index}",
                        layer=layer,
                        idempotency_key="attempt",
                        operation=lambda fault=fault: (_ for _ in ()).throw(fault),
                    )
                    self.assertEqual(status, result.status)
                    self.assertEqual(cause_type, result.cause_type)
                    self.assertTrue(result.status.terminal)

    def test_compensation_is_recorded_without_overriding_required_failure(self) -> None:
        compensated = []

        result = self.boundary.execute(
            session_id="compensation",
            layer="workflow",
            idempotency_key="write-then-fail",
            operation=lambda: (_ for _ in ()).throw(RuntimeError("commit failed")),
            compensation=lambda: compensated.append("reverted"),
        )

        self.assertEqual(OutcomeStatus.FAILED, result.status)
        self.assertEqual(["reverted"], compensated)
        self.assertEqual("SUCCEEDED", result.metadata["compensation_status"])

    def test_duplicate_operation_executes_side_effect_once_and_reuses_outcome(self) -> None:
        calls = []

        def operation():
            calls.append("called")
            return {"message": "done", "evidence": ["artifact:1"]}

        first = self.boundary.execute(
            session_id="idempotent", layer="tool", idempotency_key="call-1", operation=operation,
        )
        second = self.boundary.execute(
            session_id="idempotent", layer="tool", idempotency_key="call-1", operation=operation,
        )

        self.assertEqual(["called"], calls)
        self.assertEqual(first, second)
        self.assertEqual(OutcomeStatus.SUCCESS, second.status)

    def test_terminal_race_has_one_winner_and_persists_across_restart(self) -> None:
        started = threading.Event()
        release = threading.Event()
        results = []

        def operation():
            started.set()
            release.wait(timeout=2)
            return {"message": "winner"}

        def invoke():
            results.append(self.boundary.execute(
                session_id="race", layer="agent", idempotency_key="same", operation=operation,
            ))

        threads = [threading.Thread(target=invoke) for _ in range(2)]
        for thread in threads:
            thread.start()
        self.assertTrue(started.wait(timeout=2))
        release.set()
        for thread in threads:
            thread.join(timeout=3)

        restarted = ExecutionBoundary(StateDatabase(Path(self._tmp.name)))
        replay = restarted.execute(
            session_id="race", layer="agent", idempotency_key="same",
            operation=lambda: self.fail("terminal replay must not execute"),
        )
        self.assertEqual(2, len(results))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], replay)

    def test_cli_api_and_ui_project_the_same_repository_outcome(self) -> None:
        outcome = self.boundary.execute(
            session_id="surfaces", layer="mcp", idempotency_key="request",
            operation=lambda: (_ for _ in ()).throw(RuntimeError("peer failed")),
        )
        surfaces = OutcomeSurfaceService(StateDatabase(Path(self._tmp.name)))

        cli = surfaces.cli("surfaces")
        api = surfaces.api("surfaces")
        ui = surfaces.ui("surfaces")

        self.assertEqual(outcome.status.value, cli["outcome"]["status"])
        self.assertEqual(cli["outcome"], api["outcome"])
        self.assertEqual(api["outcome"], ui["outcome"])
        self.assertEqual(2, cli["exit_code"])
        self.assertEqual("FAIL", api["gate"])
        self.assertEqual("failed", ui["node_status"])

    def test_cancelled_process_has_no_live_worker(self) -> None:
        token = self.boundary.cancellation_token()
        result_holder = []

        def invoke():
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ResourceWarning)
                result_holder.append(self.boundary.execute_process(
                    session_id="process-cancel",
                    layer="monitor",
                    idempotency_key="long-process",
                    command=[sys.executable, "-c", "import time; time.sleep(30)"],
                    cancellation=token,
                    timeout_seconds=10,
                ))
                result_holder.append(tuple(item for item in caught if item.category is ResourceWarning))

        worker = threading.Thread(target=invoke)
        worker.start()
        deadline = time.monotonic() + 3
        while not self.boundary.active_workers("process-cancel") and time.monotonic() < deadline:
            time.sleep(0.01)
        token.cancel("user")
        worker.join(timeout=5)

        self.assertFalse(worker.is_alive())
        self.assertEqual(OutcomeStatus.CANCELLED, result_holder[0].status)
        self.assertEqual((), result_holder[1])
        self.assertEqual((), self.boundary.active_workers("process-cancel"))

    def test_production_composition_exposes_one_shared_outcome_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            composition = build_runtime_composition(
                workspace=root, state_root=root / "state",
                host_name="standalone-openai", model="fixture",
                recover_async_hooks=False,
            )

            outcome = composition.execution_boundary.execute(
                session_id="composition", layer="provider", idempotency_key="turn-1",
                operation=lambda: {"message": "done"},
            )

            self.assertEqual(
                outcome.status.value,
                composition.outcome_surfaces.api("composition")["outcome"]["status"],
            )
            self.assertIsNotNone(composition.process_sessions)


if __name__ == "__main__":
    unittest.main()
