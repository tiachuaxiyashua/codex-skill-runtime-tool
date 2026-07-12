from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.action_loop import StrictActionLoop
from runtime.codex_cli import CodexRunResult
from runtime.frontmatter import MarkdownDocument
from runtime.session import RuntimeSession
from runtime.tool_executor import ToolResult


class FakeCodex:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.responses = [
            {"status": "action_required", "actions": [{"tool": "bash", "parameters": {"command": "false"}}]},
            {"status": "final", "final": "CLAIMED_SUCCESS"},
        ]

    def exec_prompt(self, **kwargs) -> CodexRunResult:
        response = self.responses.pop(0)
        index = 2 - len(self.responses)
        message = self.root / f"message-{index}.json"
        message.write_text(json.dumps(response), encoding="utf-8")
        empty = self.root / f"empty-{index}.txt"
        empty.write_text("", encoding="utf-8")
        return CodexRunResult(
            label=f"fake-{index}",
            command=["fake-codex"],
            returncode=0,
            prompt_path=empty,
            stdout_path=empty,
            stderr_path=empty,
            last_message_path=message,
        )


class FailingExecutor:
    def execute(self, action) -> ToolResult:
        return ToolResult("bash", "ERROR", "command exited 1", {"returncode": 1})


class RaisingExecutor:
    def execute(self, action) -> ToolResult:
        raise RuntimeError("executor exploded")


class ClaimedSuccessAfterToolErrorTests(unittest.TestCase):
    def test_required_tool_error_cannot_be_overridden_by_model_final(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            session = RuntimeSession(root, "claimed-success")
            document = MarkdownDocument(root / "SKILL.md", {"name": "probe"}, "Probe", "Probe")
            loop = StrictActionLoop(
                codex=FakeCodex(root),
                session=session,
                project_root=root,
                schema_path=root / "schema.json",
                tool_executor=FailingExecutor(),
                max_steps=2,
                use_output_schema=False,
            )

            result = loop.run(
                command="probe",
                arguments="",
                skill=document,
                agent=document,
                context_bundle="",
                assume_yes=True,
                qa_mode="off",
                dry_run=False,
            )

        self.assertEqual("FAILED", result.status)
        self.assertEqual("CLAIMED_SUCCESS", result.final)
        self.assertEqual(["ERROR"], [item.status for item in result.tool_results])

    def test_unknown_tool_exception_closes_as_failed_with_cause(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            session = RuntimeSession(root, "executor-exception")
            document = MarkdownDocument(root / "SKILL.md", {"name": "probe"}, "Probe", "Probe")
            codex = FakeCodex(root)
            codex.responses = codex.responses[:1]
            loop = StrictActionLoop(
                codex=codex,
                session=session,
                project_root=root,
                schema_path=root / "schema.json",
                tool_executor=RaisingExecutor(),
                max_steps=1,
                use_output_schema=False,
            )

            result = loop.run(
                command="probe",
                arguments="",
                skill=document,
                agent=document,
                context_bundle="",
                assume_yes=True,
                qa_mode="off",
                dry_run=False,
            )

        self.assertEqual("FAILED", result.status)
        self.assertEqual("RuntimeError", result.outcome.cause_type)
        self.assertEqual("executor exploded", result.outcome.cause_message)


if __name__ == "__main__":
    unittest.main()
