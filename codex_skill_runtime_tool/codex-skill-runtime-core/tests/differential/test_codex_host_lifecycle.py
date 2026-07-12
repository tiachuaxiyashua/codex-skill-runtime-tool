from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.hosts.codex_app_server import CodexAppServerHostAdapter
from runtime.adapters.hosts.jsonrpc import LineJsonRpcClient


class CodexHostLifecycleDifferentialTests(unittest.TestCase):
    def test_real_app_server_plugin_metadata_and_authorization_lifecycle(self) -> None:
        executable = shutil.which("codex")
        self.assertIsNotNone(executable, "required local Codex binary is unavailable")
        source_plugin = CORE_ROOT.parent / "integrations" / "codex-runtime-plugin" / "universal-runtime"
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp).resolve()
            codex_home = root / "codex-home"
            codex_home.mkdir()
            marketplace = root / "marketplace"
            plugin = marketplace / "plugins" / "universal-runtime"
            shutil.copytree(source_plugin, plugin)
            manifest = marketplace / ".agents" / "plugins" / "marketplace.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({
                "name": "runtime-live",
                "interface": {"displayName": "Runtime Live"},
                "plugins": [{
                    "name": "universal-runtime",
                    "source": {"source": "local", "path": "./plugins/universal-runtime"},
                    "policy": {
                        "installation": "AVAILABLE",
                        "authentication": "ON_INSTALL",
                        "products": ["CODEX"],
                    },
                    "category": "Developer Tools",
                }],
            }), encoding="utf-8")
            environment = os.environ.copy()
            environment["CODEX_HOME"] = str(codex_home)
            with LineJsonRpcClient(
                [executable, "app-server", "--stdio"],
                timeout_seconds=30,
                cwd=str(root),
                env=environment,
            ) as rpc:
                rpc.request("initialize", {
                    "clientInfo": {"name": "runtime-plugin-live", "version": "1"},
                })
                selector = {"marketplacePath": str(manifest), "pluginName": "universal-runtime"}
                before = rpc.request("plugin/read", selector)["plugin"]
                installed = rpc.request("plugin/install", selector)
                after = rpc.request("plugin/read", selector)["plugin"]
                rpc.request("plugin/uninstall", {"pluginId": after["summary"]["id"]})
                removed = rpc.request("plugin/read", selector)["plugin"]

        self.assertFalse(before["summary"]["installed"])
        self.assertEqual("Universal Runtime", before["summary"]["interface"]["displayName"])
        self.assertEqual(["universal-runtime:use-universal-runtime"],
                         [item["name"] for item in before["skills"]])
        self.assertEqual(["universal-runtime"], before["mcpServers"])
        self.assertEqual([], before["apps"])
        self.assertEqual("ON_INSTALL", installed["authPolicy"])
        self.assertEqual([], installed["appsNeedingAuth"])
        self.assertTrue(after["summary"]["installed"])
        self.assertTrue(after["summary"]["enabled"])
        self.assertFalse(removed["summary"]["installed"])

    def test_local_app_server_start_resume_fork_and_delete(self) -> None:
        executable = shutil.which("codex")
        self.assertIsNotNone(executable, "required local Codex binary is unavailable")
        with tempfile.TemporaryDirectory() as raw_tmp, LineJsonRpcClient(
            [executable, "app-server", "--stdio"], timeout_seconds=10,
        ) as rpc:
            initialized = rpc.request("initialize", {
                "clientInfo": {"name": "runtime-host-differential", "version": "1"},
            })
            host = CodexAppServerHostAdapter(rpc=rpc)
            root = Path(raw_tmp).resolve()
            started = host.start({"cwd": str(root), "approval_policy": "never",
                                  "sandbox": "read-only"})
            turn = host.turn(started, __import__(
                "runtime.adapters.hosts.base", fromlist=["HostTurnRequest"]
            ).HostTurnRequest("Reply with exactly OK and do not call tools."))
            completed = rpc.wait_notification("turn/completed", timeout_seconds=60)
            resumed = host.resume(started)
            child = host.fork(started)
            rpc.request("thread/delete", {"threadId": child.native_session_id})
            rpc.request("thread/delete", {"threadId": started.native_session_id})

        self.assertIn("0.142.4", initialized["userAgent"])
        self.assertEqual(turn.native_turn_id, completed["params"]["turn"]["id"])
        self.assertEqual(started.native_session_id, resumed.native_session_id)
        self.assertNotEqual(started.native_session_id, child.native_session_id)

    def test_real_app_server_calls_runtime_mcp_in_thread(self) -> None:
        executable = shutil.which("codex")
        self.assertIsNotNone(executable, "required local Codex binary is unavailable")
        fixture = CORE_ROOT / "tests" / "fixtures" / "claude" / "2.1.177"
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp).resolve()
            runtime_args = [
                str(CORE_ROOT / "core_cli.py"),
                "--root", str(CORE_ROOT),
                "--target-workspace", str(root),
                "--runtime-state-root", str(root / "state"),
                "--skill-repo", str(fixture),
                "--dry-run",
                "runtime-mcp",
            ]
            command = [
                executable,
                "app-server",
                "--stdio",
                "-c", "features.plugins=false",
                "-c", "mcp_servers.openaiDeveloperDocs.enabled=false",
                "-c", "mcp_servers.gitnexus.enabled=false",
                "-c", f"mcp_servers.universal_runtime.command={json.dumps(sys.executable)}",
                "-c", f"mcp_servers.universal_runtime.args={json.dumps(runtime_args)}",
            ]
            with LineJsonRpcClient(command, timeout_seconds=30) as rpc:
                rpc.request("initialize", {
                    "clientInfo": {"name": "runtime-mcp-live", "version": "1"},
                })
                host = CodexAppServerHostAdapter(rpc=rpc)
                session = host.start({"cwd": str(root), "approval_policy": "never", "sandbox": "read-only"})
                runtime_server = host.wait_for_mcp_server(
                    session,
                    "universal_runtime",
                    required_tools=("runtime_start",),
                    timeout_seconds=10,
                )
                try:
                    result = host.call_mcp_tool(session, "universal_runtime", "runtime_start", {
                        "component": "hybrid",
                        "prompt": "Return a successful dry-run result.",
                        "host": "codex",
                        "thread_id": session.native_session_id,
                        "lineage": ["codex"],
                    })
                except Exception as exc:
                    self.fail(f"{exc}; app_server_stderr={rpc.stderr_text}")
                rpc.request("thread/delete", {"threadId": session.native_session_id})

        self.assertIn("runtime_start", runtime_server["tools"])
        self.assertEqual("universal-agent-runtime", runtime_server["serverInfo"]["name"])
        self.assertFalse(result.get("isError", False), result)
        self.assertEqual("SUCCESS", result["structuredContent"]["status"])
        self.assertEqual(session.native_session_id, result["structuredContent"]["thread_id"])

    def test_codex_model_selects_runtime_mcp_and_runs_mixed_skill(self) -> None:
        executable = shutil.which("codex")
        self.assertIsNotNone(executable, "required local Codex binary is unavailable")
        fixture = CORE_ROOT / "tests" / "fixtures" / "claude" / "2.1.177"
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp).resolve()
            runtime_args = [
                str(CORE_ROOT / "core_cli.py"),
                "--root", str(CORE_ROOT),
                "--target-workspace", str(root),
                "--runtime-state-root", str(root / "state"),
                "--skill-repo", str(fixture),
                "--dry-run",
                "runtime-mcp",
            ]
            command = [
                executable,
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                "--json",
                "-c", "features.plugins=false",
                "-c", "mcp_servers.openaiDeveloperDocs.enabled=false",
                "-c", "mcp_servers.gitnexus.enabled=false",
                "-c", f"mcp_servers.universal_runtime.command={json.dumps(sys.executable)}",
                "-c", f"mcp_servers.universal_runtime.args={json.dumps(runtime_args)}",
                (
                    "Call runtime_start from the universal_runtime MCP server exactly once. Use exactly this "
                    "arguments object: {\"component\":\"hybrid\",\"prompt\":\"Return a successful dry-run "
                    "result.\",\"host\":\"codex\",\"thread_id\":\"codex-live-thread\","
                    "\"lineage\":[\"codex\"]}. "
                    "Reply exactly CODEX_RUNTIME_SUCCESS only when the tool result status is SUCCESS."
                ),
            ]
            environment = os.environ.copy()
            environment["CLAUDE_CONFIG_DIR"] = str(root / "isolated-claude")
            completed = subprocess.run(
                command,
                cwd=root,
                env=environment,
                text=True,
                capture_output=True,
                timeout=180,
                check=False,
            )

        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        calls = [
            event["item"] for event in events
            if event.get("type") == "item.completed"
            and event.get("item", {}).get("type") == "mcp_tool_call"
            and event["item"].get("server") == "universal_runtime"
            and event["item"].get("tool") == "runtime_start"
        ]
        self.assertEqual(1, len(calls), events)
        self.assertEqual("completed", calls[0]["status"], calls[0])
        self.assertIsNone(calls[0].get("error"))
        self.assertEqual("SUCCESS", calls[0]["result"]["structured_content"]["status"])
        messages = [
            event["item"]["text"] for event in events
            if event.get("type") == "item.completed"
            and event.get("item", {}).get("type") == "agent_message"
        ]
        self.assertEqual("CODEX_RUNTIME_SUCCESS", messages[-1])


if __name__ == "__main__":
    unittest.main()
