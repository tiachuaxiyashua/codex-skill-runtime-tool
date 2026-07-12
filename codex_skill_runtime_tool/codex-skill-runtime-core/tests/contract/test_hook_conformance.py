from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.hooks import HookDispatcher, hook_block_reason, hook_updated_input


class HookConformanceTests(unittest.TestCase):
    def _dispatcher(self, root: Path, hooks, **kwargs) -> HookDispatcher:
        settings = root / "settings.json"
        settings.write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
        return HookDispatcher(settings, root, **kwargs)

    def test_matcher_order_scope_and_decision_short_circuit_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            dispatcher = self._dispatcher(root, {"PreToolUse": [
                {"matcher": "Read|Write", "hooks": [
                    {"type": "command", "command": f"{sys.executable} -c 'print(1)'"},
                    {"type": "command", "command": f"{sys.executable} -c 'import sys; sys.exit(2)'"},
                ]},
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "ignored"}]},
            ]})

            results = dispatcher.fire("PreToolUse", matcher_value="Read")

        self.assertEqual(2, len(results))
        self.assertEqual([0, 2], [item.returncode for item in results])
        self.assertIn("blocked", hook_block_reason(results).lower())

    def test_duplicate_hook_identity_executes_once(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            hook = {"type": "command", "command": f"{sys.executable} -c 'print(1)'"}
            dispatcher = self._dispatcher(root, {"Stop": [
                {"matcher": "", "hooks": [hook]}, {"matcher": "", "hooks": [hook]},
            ]})

            results = dispatcher.fire("Stop")

        self.assertEqual(1, len(results))

    def test_command_prompt_and_skill_handlers_preserve_outcomes(self) -> None:
        def prompt_runner(prompt, payload, session, plugin_root, timeout):
            return subprocess.CompletedProcess(
                ["prompt"], 0,
                json.dumps({"hookSpecificOutput": {
                    "permissionDecision": "allow", "updatedInput": {"path": "updated"},
                }}), "",
            )

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            dispatcher = self._dispatcher(root, {"PreToolUse": [{"hooks": [
                {"type": "command", "command": f"{sys.executable} -c 'print(\"ok\")'"},
                {"type": "prompt", "prompt": "decide", "timeout": 2},
                {"type": "skill", "skill": "review"},
            ]}]}, prompt_runner=prompt_runner)

            results = dispatcher.fire("PreToolUse", matcher_value="Read")

        self.assertEqual(["command", "prompt", "skill"], [
            "skill" if item.command.startswith("skill:") else
            "prompt" if item.command.startswith("prompt:") else "command"
            for item in results
        ])
        self.assertEqual({"path": "updated"}, hook_updated_input(results))
        self.assertEqual("allow", results[1].permission_decision)

    def test_malformed_and_unknown_handlers_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            dispatcher = self._dispatcher(root, {"Stop": [{"hooks": [
                {"type": "command"}, {"type": "future", "value": "x"},
            ]}]})

            results = dispatcher.fire("Stop")

        self.assertEqual(2, len(results))
        self.assertTrue(all(item.returncode != 0 for item in results))
        self.assertIn("required", results[0].stderr)
        self.assertIn("unsupported", results[1].stderr)

    def test_prompt_runner_exception_and_timeout_are_fail_closed(self) -> None:
        def broken(*args):
            raise TimeoutError("prompt timed out")

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            dispatcher = self._dispatcher(root, {"Stop": [{"hooks": [
                {"type": "prompt", "prompt": "verify", "timeout": 1},
            ]}]}, prompt_runner=broken)

            results = dispatcher.fire("Stop")

        self.assertEqual(1, len(results))
        self.assertEqual(124, results[0].returncode)
        self.assertIn("timed out", results[0].stderr)
        self.assertIn("timed out", hook_block_reason(results))

    def test_agent_handler_rejects_non_json_success_output(self) -> None:
        def malformed(*args):
            return subprocess.CompletedProcess(["agent"], 0, "not-json", "")

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            dispatcher = self._dispatcher(root, {"Stop": [{"hooks": [
                {"type": "agent", "prompt": "verify"},
            ]}]}, agent_runner=malformed)

            results = dispatcher.fire("Stop")

        self.assertNotEqual(0, results[0].returncode)
        self.assertIn("JSON object", results[0].stderr)
        self.assertIn("JSON object", hook_block_reason(results))

    def test_agent_handler_success_failure_timeout_and_invalid_shape_are_normalized(self) -> None:
        calls = []

        def agent_runner(agent, prompt, payload, session, plugin_root, timeout):
            calls.append((agent, prompt, payload["hook_event_name"], timeout))
            if prompt == "timeout":
                raise TimeoutError("agent hook timed out")
            if prompt == "failure":
                raise RuntimeError("agent hook failed")
            return subprocess.CompletedProcess(
                ["agent"], 0, json.dumps({"decision": "allow", "reason": "verified"}), "",
            )

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            dispatcher = self._dispatcher(root, {"Stop": [{"hooks": [
                {"type": "agent", "prompt": "verify", "agent": "reviewer", "timeout": 9},
                {"type": "agent", "prompt": "failure"},
                {"type": "agent", "prompt": "timeout", "timeout": 1},
                {"type": "agent"},
            ]}]}, agent_runner=agent_runner)

            results = dispatcher.fire("Stop")

        self.assertEqual([0, 1, 124, 1], [item.returncode for item in results])
        self.assertEqual(("reviewer", "verify", "Stop", 9), calls[0])
        self.assertEqual("allow", results[0].decision)
        self.assertIn("agent hook failed", results[1].stderr)
        self.assertIn("agent hook timed out", results[2].stderr)
        self.assertIn("required field missing: prompt", results[3].stderr)

    def test_agent_handler_rejects_unsupported_events_and_does_not_reenter(self) -> None:
        calls = []
        dispatcher = None

        def agent_runner(agent, prompt, payload, session, plugin_root, timeout):
            calls.append(payload["hook_event_name"])
            nested = dispatcher.fire("SubagentStop")
            self.assertTrue(nested[0].skipped)
            return subprocess.CompletedProcess(["agent"], 0, '{"decision":"allow"}', "")

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            dispatcher = self._dispatcher(root, {
                "SessionStart": [{"hooks": [{"type": "agent", "prompt": "invalid"}]}],
                "Stop": [{"hooks": [{"type": "agent", "prompt": "verify"}]}],
                "SubagentStop": [{"hooks": [{"type": "agent", "prompt": "nested"}]}],
            }, agent_runner=agent_runner)

            invalid = dispatcher.fire("SessionStart")
            result = dispatcher.fire("Stop")

        self.assertNotEqual(0, invalid[0].returncode)
        self.assertIn("not supported for event SessionStart", invalid[0].stderr)
        self.assertEqual(0, result[0].returncode)
        self.assertEqual(["Stop"], calls)

    def test_prompt_handler_rejects_events_unsupported_by_claude(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            dispatcher = self._dispatcher(root, {
                "SessionStart": [{"hooks": [{"type": "prompt", "prompt": "invalid"}]}],
                "Setup": [{"hooks": [{"type": "prompt", "prompt": "invalid"}]}],
                "SubagentStart": [{"hooks": [{"type": "prompt", "prompt": "invalid"}]}],
            }, prompt_runner=lambda *args: subprocess.CompletedProcess(["prompt"], 0, "{}", ""))

            results = [dispatcher.fire(event)[0] for event in ("SessionStart", "Setup", "SubagentStart")]

        self.assertTrue(all(item.returncode != 0 for item in results))
        self.assertTrue(all("not supported for event" in item.stderr for item in results))

    def test_block_decision_wins_over_earlier_ask_and_allow(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            dispatcher = self._dispatcher(root, {"PreToolUse": [{"hooks": [
                {"type": "command", "command": f"{sys.executable} -c 'print(\"{{\\\"permissionDecision\\\":\\\"allow\\\"}}\")'"},
                {"type": "command", "command": f"{sys.executable} -c 'print(\"{{\\\"permissionDecision\\\":\\\"ask\\\",\\\"reason\\\":\\\"approval first\\\"}}\")'"},
                {"type": "command", "command": f"{sys.executable} -c 'print(\"{{\\\"decision\\\":\\\"block\\\",\\\"reason\\\":\\\"policy block\\\"}}\")'"},
            ]}]})

            results = dispatcher.fire("PreToolUse", matcher_value="Write")

        self.assertEqual(["allow", "ask", None], [item.permission_decision for item in results])
        self.assertEqual("policy block", hook_block_reason(results))


if __name__ == "__main__":
    unittest.main()
