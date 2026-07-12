from __future__ import annotations

import sys
import unittest
import json
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.gates import gate_from_outcome
from runtime.action_loop import ActionLoopResult
from runtime.outcomes.model import ExecutionOutcome, OutcomeStatus
from runtime.outcomes.reducer import transition_outcome
from runtime.outcomes.surfaces import exit_code_for_outcome, node_status_for_outcome, serialize_outcome
from runtime.schemas import action_result_schema_path, schema_path


class OutcomeSurfaceTests(unittest.TestCase):
    def test_packaged_schema_api_resolves_known_resources(self) -> None:
        self.assertTrue(action_result_schema_path().is_file())
        self.assertEqual(action_result_schema_path(), schema_path("action-result.schema.json"))
        with self.assertRaises(ValueError):
            schema_path("../outside.json")

    def test_strict_action_schema_can_express_optional_and_recovery_contract(self) -> None:
        schema = json.loads((CORE_ROOT / "schemas" / "action-result.schema.json").read_text(encoding="utf-8"))
        properties = schema["properties"]["actions"]["items"]["properties"]

        self.assertEqual("boolean", properties["optional"]["type"])
        self.assertEqual("string", properties["recovery_key"]["type"])
        self.assertEqual("boolean", properties["recovers"]["type"])
    def test_each_terminal_has_consistent_gate_exit_node_and_json_projection(self) -> None:
        expected = {
            OutcomeStatus.SUCCESS: ("PASS", 0, "done"),
            OutcomeStatus.DEGRADED: ("WARN", 0, "done"),
            OutcomeStatus.FAILED: ("FAIL", 2, "failed"),
            OutcomeStatus.BLOCKED: ("BLOCKED", 2, "blocked"),
            OutcomeStatus.CANCELLED: ("CANCELLED", 2, "cancelled"),
        }
        for status, projection in expected.items():
            with self.subTest(status=status):
                outcome = transition_outcome(ExecutionOutcome.running(), status, message="reason")
                gate = gate_from_outcome("STRICT", outcome)
                self.assertEqual(projection[0], gate.status)
                self.assertEqual(projection[1], exit_code_for_outcome(outcome))
                self.assertEqual(projection[2], node_status_for_outcome(outcome))
                self.assertEqual(status.value, serialize_outcome(outcome)["status"])
                self.assertEqual(outcome, gate.outcome)

    def test_action_loop_keeps_final_as_success_compatibility_projection(self) -> None:
        success = transition_outcome(ExecutionOutcome.running(), OutcomeStatus.SUCCESS, message="done")
        failed = transition_outcome(ExecutionOutcome.running(), OutcomeStatus.FAILED, message="failed")

        self.assertEqual("FINAL", ActionLoopResult(success, "done").status)
        self.assertEqual("FAILED", ActionLoopResult(failed, "claimed done").status)


if __name__ == "__main__":
    unittest.main()
