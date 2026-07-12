from __future__ import annotations

import sys
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.outcomes.model import ExecutionOutcome, OutcomeStatus, OutcomeTransitionError, ToolObservation
from runtime.outcomes.reducer import reduce_final_outcome, transition_outcome


class OutcomeStateMachineTests(unittest.TestCase):
    def test_running_can_transition_to_each_terminal_once(self) -> None:
        for status in (
            OutcomeStatus.SUCCESS,
            OutcomeStatus.FAILED,
            OutcomeStatus.BLOCKED,
            OutcomeStatus.CANCELLED,
            OutcomeStatus.DEGRADED,
        ):
            with self.subTest(status=status):
                result = transition_outcome(ExecutionOutcome.running(), status, message="done")
                self.assertEqual(status, result.status)
                with self.assertRaises(OutcomeTransitionError):
                    transition_outcome(result, OutcomeStatus.SUCCESS)

    def test_required_tool_statuses_fail_closed(self) -> None:
        expected = {
            "ERROR": OutcomeStatus.FAILED,
            "BLOCKED": OutcomeStatus.BLOCKED,
            "CANCELLED": OutcomeStatus.CANCELLED,
            "TIMEOUT": OutcomeStatus.FAILED,
            "MYSTERY": OutcomeStatus.FAILED,
        }
        for raw_status, final_status in expected.items():
            with self.subTest(raw_status=raw_status):
                outcome = reduce_final_outcome(
                    [ToolObservation("step-1", "tool", raw_status, summary="probe")],
                    claimed_final="CLAIMED_SUCCESS",
                )
                self.assertEqual(final_status, outcome.status)
                self.assertEqual(("step-1",), outcome.failed_step_ids)
                self.assertIn(raw_status, outcome.message)

    def test_optional_failure_is_degraded_and_retained(self) -> None:
        observation = ToolObservation("step-1", "optional-tool", "ERROR", required=False, summary="unavailable")

        outcome = reduce_final_outcome([observation], claimed_final="completed without optional data")

        self.assertEqual(OutcomeStatus.DEGRADED, outcome.status)
        self.assertEqual((observation,), outcome.observations)
        self.assertEqual(("step-1",), outcome.failed_step_ids)

    def test_explicit_recovery_allows_success_and_retains_both_observations(self) -> None:
        failed = ToolObservation("step-1", "write", "ERROR", recovery_key="artifact-a")
        recovered = ToolObservation("step-2", "write", "OK", recovery_key="artifact-a", recovers=True)

        outcome = reduce_final_outcome([failed, recovered], claimed_final="recovered")

        self.assertEqual(OutcomeStatus.SUCCESS, outcome.status)
        self.assertEqual((failed, recovered), outcome.observations)
        self.assertEqual((), outcome.failed_step_ids)
        self.assertEqual(("step-1",), outcome.recovered_step_ids)

    def test_success_requires_no_failed_observations(self) -> None:
        outcome = reduce_final_outcome(
            [ToolObservation("step-1", "read", "OK", evidence=("artifact:1",))],
            claimed_final="done",
        )

        self.assertEqual(OutcomeStatus.SUCCESS, outcome.status)
        self.assertEqual(("artifact:1",), outcome.evidence)


if __name__ == "__main__":
    unittest.main()
