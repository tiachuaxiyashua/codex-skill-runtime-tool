from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = CORE_ROOT.parent
UI_BACKEND = PROJECT_ROOT / "codex-skill-runtime-ui" / "backend"
for path in (CORE_ROOT, UI_BACKEND):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from runtime.adapters.tools.base import ToolContext, ToolStatus
from runtime.adapters.tools.computer import PlaywrightComputerToolProvider
from server import RuntimeUIHandler, ServerState


class RuntimeUiAgentViewTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node") and shutil.which("playwright"),
                         "Node and Playwright are required for the Runtime UI gate")
    def test_twenty_sessions_switch_and_cancel_without_cross_talk(self) -> None:
        process = None
        server = None
        thread = None
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            state_root = root / "state"
            workspace_root = root / "workspaces"
            runtime_env = root / "runtime.env"
            runtime_env.write_text(
                f"SKILL_RUNTIME_STATE_ROOT={state_root}\n"
                f"SKILL_RUNTIME_TARGET_WORKSPACE={workspace_root}\n"
                f"SKILL_RUNTIME_SKILL_REPOS={CORE_ROOT / 'tests/fixtures/claude/2.1.177'}\n",
                encoding="utf-8",
            )
            sessions_root = state_root / "sessions"
            for index in range(20):
                session_id = f"session-{index:02d}"
                workspace = workspace_root / session_id
                workspace.mkdir(parents=True)
                session = sessions_root / session_id
                session.mkdir(parents=True)
                status = "running" if index == 0 else "done"
                (session / "session-state.json").write_text(json.dumps({
                    "id": session_id,
                    "label": f"Session {index:02d}",
                    "status": status,
                    "root": str(workspace),
                    "current_skill": f"skill-{index:02d}",
                    "current_agents": [{
                        "name": f"agent-{index:02d}",
                        "status": status,
                        "current_action": f"token-{index:02d}",
                    }],
                    "metadata": {"ui_project_id": "default"},
                }), encoding="utf-8")
                (session / "summary.json").write_text(json.dumps({
                    "label": f"Session {index:02d}",
                    "status": status,
                    "notes": f"isolated-token-{index:02d}",
                    "metadata": {"ui_project_id": "default"},
                }), encoding="utf-8")

            state = ServerState(runtime_env=runtime_env, state_root=state_root)
            process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            job = state.jobs.create(
                operation="run",
                command=[sys.executable, "-c", "import time; time.sleep(60)"],
                cwd=workspace_root / "session-00",
                stdout=root / "session-00.out",
                stderr=root / "session-00.err",
                metadata={"session_id": "session-00", "target_workspace": str(workspace_root / "session-00")},
            )
            state.jobs.mark_started(job.id, pid=process.pid)
            state.processes[job.id] = {"process": process}
            RuntimeUIHandler.state = state
            server = ThreadingHTTPServer(("127.0.0.1", 0), RuntimeUIHandler)
            state.server = server
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                artifact_root = Path(os.environ.get("SKILL_RUNTIME_E2E_ARTIFACT_ROOT", root / "artifacts"))
                context = ToolContext("agent-view", root, artifact_root)
                with PlaywrightComputerToolProvider(root / "computer") as computer:
                    opened = computer.execute(
                        "open", {"url": f"http://127.0.0.1:{server.server_port}/"}, context,
                    )
                    loaded = computer.execute(
                        "wait", {"selector": '.session-item[data-session="session-19"]'}, context,
                    )
                    inventory = computer.execute("observe", {}, context)
                    computer.execute(
                        "click", {"selector": '.session-open[data-session="session-07"]'}, context,
                    )
                    computer.execute(
                        "wait", {"selector": "#session-title", "text": "session-07"}, context,
                    )
                    seventh = computer.execute("observe", {}, context)
                    computer.execute(
                        "click", {"selector": '.session-open[data-session="session-14"]'}, context,
                    )
                    computer.execute(
                        "wait", {"selector": "#session-title", "text": "session-14"}, context,
                    )
                    fourteenth = computer.execute("observe", {}, context)
                    computer.execute(
                        "click", {"selector": '.session-stop[data-session="session-00"]'}, context,
                    )
                    stopped = computer.execute(
                        "wait", {
                            "selector": '.session-item[data-session="session-00"] .pill',
                            "text": "cancelled",
                            "timeout_ms": 10000,
                        }, context,
                    )
                    after_cancel = computer.execute("observe", {}, context)
                    screenshot = computer.execute("screenshot", {}, context)

                process.wait(timeout=5)
                persisted_job = state.jobs.get(job.id)
            finally:
                if server is not None:
                    server.shutdown()
                    server.server_close()
                if thread is not None:
                    thread.join(timeout=3)
                if process is not None and process.poll() is None:
                    process.terminate()
                    process.wait(timeout=3)

        self.assertEqual(ToolStatus.OK, opened.status)
        self.assertEqual("Codex Skill Runtime", opened.output["title"])
        self.assertEqual(ToolStatus.OK, loaded.status, loaded.message)
        self.assertTrue(all(f"Session {index:02d}" in inventory.output["text"] for index in range(20)))
        self.assertIn("agent-07", seventh.output["text"])
        self.assertIn("skill-07", seventh.output["text"])
        self.assertNotIn("agent-14", seventh.output["text"])
        self.assertIn("agent-14", fourteenth.output["text"])
        self.assertIn("skill-14", fourteenth.output["text"])
        self.assertNotIn("agent-07", fourteenth.output["text"])
        self.assertEqual(ToolStatus.OK, stopped.status, stopped.message)
        self.assertIn("session-14", after_cancel.output["text"])
        self.assertIn("agent-14", after_cancel.output["text"])
        self.assertEqual([], after_cancel.output["console_errors"])
        self.assertEqual("cancelled", persisted_job["status"])
        self.assertGreater(screenshot.artifacts[0].size_bytes, 1000)


if __name__ == "__main__":
    unittest.main()
