from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class ClaudeWorkflowLiveTests(unittest.TestCase):
    """FMT-14 discovery and run trace against Claude Code 2.1.177."""

    def test_named_javascript_workflow_is_discovered_and_runs(self) -> None:
        executable = shutil.which("claude")
        self.assertIsNotNone(executable, "Claude Code is required for the live workflow gate")
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / ".claude" / "workflows" / "runtime-probe.js"
            path.parent.mkdir(parents=True)
            path.write_text(
                "export const meta = {\n"
                "  name: 'runtime-probe',\n"
                "  description: 'Return a deterministic runtime token',\n"
                "  whenToUse: 'Use only for the runtime compatibility probe',\n"
                "  phases: [{ title: 'Probe', detail: 'Return the supplied token' }],\n"
                "}\n"
                "phase('Probe')\n"
                "log(`runtime workflow ${args.token}`)\n"
                "return { token: args.token, status: 'ok' }\n",
                encoding="utf-8",
            )
            completed = subprocess.run(
                [
                    executable, "-p", "--model", "sonnet", "--permission-mode", "dontAsk",
                    "--tools", "Workflow", "--output-format", "stream-json", "--verbose",
                    "/runtime-probe {\"token\":\"CLAUDE_WORKFLOW_OK\"}",
                ],
                cwd=root, text=True, capture_output=True, timeout=120, check=False,
            )

        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        tool_uses = [
            item for event in events if event.get("type") == "assistant"
            for item in event.get("message", {}).get("content", [])
            if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name") == "Workflow"
        ]
        self.assertEqual(1, len(tool_uses), completed.stdout + completed.stderr)
        self.assertEqual("runtime-probe", tool_uses[0]["input"]["name"])
        self.assertEqual("CLAUDE_WORKFLOW_OK", tool_uses[0]["input"]["args"]["token"])
        serialized = json.dumps(events, ensure_ascii=False)
        self.assertIn("CLAUDE_WORKFLOW_OK", serialized)
        self.assertTrue(any(token in serialized for token in ("workflow", "task_id", "runId")))


if __name__ == "__main__":
    unittest.main()
