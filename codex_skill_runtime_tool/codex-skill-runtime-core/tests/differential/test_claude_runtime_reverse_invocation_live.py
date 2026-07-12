from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = CORE_ROOT.parent


class ClaudeRuntimeReverseInvocationLiveTests(unittest.TestCase):
    """HST-07/MCP-13 real Claude thread -> Runtime MCP -> Claude thread."""

    def test_claude_thread_calls_runtime_discover_and_receives_components(self) -> None:
        executable = shutil.which("claude")
        self.assertIsNotNone(executable, "Claude Code is required for reverse invocation")
        plugin = PROJECT_ROOT / "integrations" / "claude-runtime-plugin" / "universal-runtime"
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            state = root / "state"
            config = root / "runtime-mcp.json"
            config.write_text(json.dumps({"mcpServers": {"universal-runtime": {
                "command": sys.executable,
                "args": [
                    str(CORE_ROOT / "core_cli.py"),
                    "--root", str(CORE_ROOT),
                    "--target-workspace", str(root),
                    "--runtime-state-root", str(state),
                    "--skill-repo", str(CORE_ROOT / "tests" / "fixtures" / "claude" / "2.1.177"),
                    "runtime-mcp",
                ],
            }}}), encoding="utf-8")
            completed = subprocess.run(
                [
                    executable, "-p", "--model", "sonnet", "--permission-mode", "dontAsk",
                    "--plugin-dir", str(plugin), "--mcp-config", str(config), "--strict-mcp-config",
                    "--tools", "Skill,mcp__universal-runtime__runtime_discover",
                    "--allowed-tools", "mcp__universal-runtime__runtime_discover",
                    "--output-format", "stream-json", "--verbose",
                    "Use the use-universal-runtime skill. Call runtime_discover exactly once and reply "
                    "with whether a component named hybrid exists.",
                ],
                cwd=root, text=True, capture_output=True, timeout=120, check=False,
            )

        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        calls = [
            item for event in events if event.get("type") == "assistant"
            for item in event.get("message", {}).get("content", [])
            if isinstance(item, dict) and item.get("type") == "tool_use"
            and item.get("name") == "mcp__universal-runtime__runtime_discover"
        ]
        self.assertEqual(1, len(calls))
        serialized = json.dumps(events, ensure_ascii=False)
        self.assertIn('"name": "hybrid"', serialized)
        init = next(event for event in events if event.get("type") == "system" and event.get("subtype") == "init")
        self.assertTrue(any(server["name"] == "universal-runtime" and server["status"] == "connected"
                            for server in init["mcp_servers"]))
        self.assertIn("hybrid", events[-1]["result"].lower())
        self.assertEqual(init["session_id"], events[-1]["session_id"])


if __name__ == "__main__":
    unittest.main()
