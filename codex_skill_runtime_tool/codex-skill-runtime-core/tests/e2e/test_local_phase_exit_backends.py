from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.tools.base import ToolContext, ToolStatus
from runtime.adapters.tools.browser import BrowserToolProvider
from runtime.adapters.tools.computer import PlaywrightComputerToolProvider
from runtime.adapters.tools.mcp.apps import McpAppReferenceHost, McpAppsBridge
from runtime.adapters.tools.mcp.provider import McpToolProvider
from runtime import ide
from runtime.orchestration import automations, channels
from runtime.orchestration.workflows import WorkflowService
from runtime.state.database import StateDatabase
from runtime.state.repository import StateRepository


class _BrowserHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/computer":
            body = b"""<!doctype html><title>Computer Fixture</title>
                <label>Name <input id='name'></label>
                <button id='submit' onclick=\"document.querySelector('#result').textContent='hello '+document.querySelector('#name').value\">Submit</button>
                <p id='result'>waiting</p>"""
        elif self.path == "/":
            body = b"<title>Home</title><a href='/result'>Open result</a>"
        else:
            body = b"<title>Result</title><p>runtime browser recovered</p>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *_args):
        return


class LocalPhaseExitBackendTests(unittest.TestCase):
    """Live local backends for BG-05/BG-06/TLS-04/TLS-08."""

    def test_bg05_webhook_pairing_attachment_identity_and_replay(self) -> None:
        self.assertTrue(hasattr(channels, "ChannelAttachment"), "BG-05 requires durable channel attachments")
        ChannelAttachment = channels.ChannelAttachment
        ChannelService = channels.ChannelService
        PairingError = channels.PairingError
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            StateRepository(database).upsert_session("thread-1", label="channel", status="running")
            service = ChannelService(database)
            channel = service.create(
                "webhook",
                identity={"provider": "fixture-webhook", "account": "acct-1", "session_id": "thread-1"},
                pairing={"senders": ["alice"]},
            )
            with self.assertRaises(PairingError):
                service.ingest(channel.id, event_id="bad", sender="mallory", payload={})

            event = service.ingest(
                channel.id,
                event_id="evt-1",
                sender="alice",
                payload={"text": "build finished"},
                attachments=(ChannelAttachment("report.txt", "text/plain", b"phase one evidence"),),
            )
            duplicate = service.ingest(
                channel.id,
                event_id="evt-1",
                sender="alice",
                payload={"text": "must not replace"},
            )
            service.ack(channel.id, event.event_id)
            replayed = service.replay(channel.id)
            content = service.read_attachment(event.attachments[0].digest)

        self.assertEqual(event.id, duplicate.id)
        self.assertEqual(b"phase one evidence", content)
        self.assertEqual("acct-1", event.identity["account"])
        self.assertEqual("thread-1", event.session_id)
        self.assertEqual("report.txt", event.attachments[0].name)
        self.assertTrue(replayed[0].acked)

    def test_bg06_scheduler_triggers_workflow_forbids_overlap_and_recovers_missed_run(self) -> None:
        self.assertTrue(hasattr(automations, "AutomationRunner"), "BG-06 requires a scheduler runner")
        AutomationRunner = automations.AutomationRunner
        AutomationService = automations.AutomationService
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            calls: list[str] = []
            workflows = WorkflowService(
                database,
                handlers={"record": lambda inputs: calls.append(inputs["_runtime_inputs"]["value"]) or {"ok": True}},
            )
            automation_service = AutomationService(database)
            automation = automation_service.create(
                "heartbeat",
                trigger={"type": "interval", "seconds": 60},
                next_run_at=100,
                timezone="UTC",
                missed_run_policy="run_once",
                concurrency_policy="forbid",
                workflow_ref="health",
            )
            runner = AutomationRunner(
                automation_service,
                workflows,
                definitions={"health": ({"id": "check", "handler": "record", "inputs": {"value": "ran"}},)},
            )

            executions = runner.tick(now=220)
            restarted = AutomationRunner(
                AutomationService(StateDatabase(root)),
                WorkflowService(StateDatabase(root), handlers=workflows.handlers),
                definitions=runner.definitions,
            )
            after_restart = restarted.tick(now=221)

            active = automation_service.claim(automation.id, now=280)
            with self.assertRaisesRegex(RuntimeError, "overlap"):
                automation_service.claim(automation.id, now=280)
            automation_service.complete(active.id, now=281)

        self.assertEqual(["ran"], calls)
        self.assertEqual("SUCCESS", executions[0].workflow.status)
        self.assertEqual("COMPLETED", executions[0].automation_run.status)
        self.assertEqual((), after_restart)

    def test_tls04_http_browser_click_find_and_restart_recovery(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _BrowserHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as raw_tmp:
                root = Path(raw_tmp)
                session = root / "browser-session"
                context = ToolContext("session", root, root / "artifacts")
                provider = BrowserToolProvider(session)
                opened = provider.execute(
                    "open", {"url": f"http://127.0.0.1:{server.server_port}/"}, context,
                )
                clicked = provider.execute("click", {"text": "Open result"}, context)
                found = provider.execute("find", {"pattern": "browser recovered"}, context)
                restarted = BrowserToolProvider(session).execute("observe", {}, context)
                recovered_artifact_exists = restarted.artifacts[0].path.is_file()

            self.assertEqual(ToolStatus.OK, opened.status)
            self.assertEqual("Result", clicked.output["title"])
            self.assertEqual(1, len(found.output["matches"]))
            self.assertEqual(clicked.output["url"], restarted.output["url"])
            self.assertTrue(recovered_artifact_exists)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

    @unittest.skipUnless(shutil.which("node") and shutil.which("playwright"),
                         "Node and Playwright are required for the real computer gate")
    def test_tls05_playwright_computer_completes_gui_task_and_screenshot(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _BrowserHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as raw_tmp:
                root = Path(raw_tmp)
                context = ToolContext("computer-session", root, root / "artifacts")
                with PlaywrightComputerToolProvider(root / "computer") as provider:
                    opened = provider.execute(
                        "open", {"url": f"http://127.0.0.1:{server.server_port}/computer"}, context,
                    )
                    provider.execute("click", {"selector": "#name"}, context)
                    typed = provider.execute("type", {"selector": "#name", "text": "runtime"}, context)
                    submitted = provider.execute("click", {"selector": "#submit"}, context)
                    observed = provider.execute("observe", {}, context)
                    screenshot = provider.execute("screenshot", {}, context)
                    health = provider.health()

                artifact = screenshot.artifacts[0]
                png = artifact.path.read_bytes()

            self.assertEqual(ToolStatus.OK, opened.status)
            self.assertEqual(ToolStatus.OK, typed.status)
            self.assertEqual(ToolStatus.OK, submitted.status)
            self.assertIn("hello runtime", observed.output["text"])
            self.assertEqual("playwright-chromium", health["backend"])
            self.assertTrue(artifact.path.name.endswith(".png"))
            self.assertGreater(len(png), 1000)
            self.assertEqual(b"\x89PNG\r\n\x1a\n", png[:8])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

    @unittest.skipUnless(shutil.which("node") and shutil.which("playwright"),
                         "Node and Playwright are required for the interactive MCP App gate")
    def test_mcp18_interactive_ui_resource_round_trip(self) -> None:
        class InteractiveMcpSession:
            def list_tools(self):
                return ({
                    "name": "show_report",
                    "inputSchema": {"type": "object"},
                    "_meta": {"ui/resourceUri": "ui://runtime/report"},
                },)

            def list_resources(self):
                return ({"uri": "ui://runtime/report", "name": "Runtime Report",
                         "mimeType": "text/html"},)

            def read_resource(self, uri):
                return {"contents": ({
                    "uri": uri,
                    "mimeType": "text/html",
                    "text": """<!doctype html><html><head><title>Runtime MCP App</title></head><body>
                        <h1>Runtime Report</h1><p id='result'>waiting</p><button id='ack'>Acknowledge</button>
                        <script>
                        addEventListener('message', event => {
                          if (event.data && event.data.method === 'ui/notifications/tool-result') {
                            document.querySelector('#result').textContent = event.data.params.structuredContent.report;
                          }
                        });
                        document.querySelector('#ack').addEventListener('click', () => parent.postMessage({
                          jsonrpc: '2.0', method: 'ui/message', params: { action: 'acknowledged' }
                        }, '*'));
                        </script></body></html>""",
                },)}

            def call_tool(self, name, arguments, progress_token=None):
                return {
                    "content": ({"type": "text", "text": "ready"},),
                    "structuredContent": {"report": "interactive ready"},
                    "_meta": {"ui/messages": ({"type": "status", "text": "rendered"},)},
                    "artifactRefs": ({"id": "report-json"},),
                }

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            context = ToolContext("mcp-app-session", root, root / "artifacts")
            result = McpToolProvider(
                InteractiveMcpSession(), apps=McpAppsBridge(ui_capable=True),
            ).execute("show_report", {}, context)
            presentation = next(event for event in result.events if event["type"] == "mcp.app.presentation")
            document = McpAppReferenceHost().materialize(presentation, root / "host")
            with PlaywrightComputerToolProvider(root / "computer") as computer:
                opened = computer.execute("open", {"url": document.path.as_uri()}, context)
                frame = computer.execute("observe", {"frame_selector": "#mcp-app-view"}, context)
                clicked = computer.execute(
                    "click", {"frame_selector": "#mcp-app-view", "selector": "#ack"}, context,
                )
                waited = computer.execute(
                    "wait", {"selector": "#mcp-app-host-events", "text": "acknowledged", "timeout_ms": 5000},
                    context,
                )
                host = computer.execute("observe", {}, context)
                screenshot = computer.execute("screenshot", {}, context)

        self.assertEqual(ToolStatus.OK, opened.status)
        self.assertEqual("MCP App Host", opened.output["title"])
        self.assertIn("Runtime Report", frame.output["text"])
        self.assertIn("interactive ready", frame.output["text"])
        self.assertEqual(ToolStatus.OK, clicked.status)
        self.assertEqual(ToolStatus.OK, waited.status, waited.message)
        self.assertIn("acknowledged", host.output["text"])
        self.assertEqual([], host.output["console_errors"])
        self.assertEqual(({"id": "report-json"},), presentation["artifact_refs"])
        self.assertGreater(screenshot.artifacts[0].size_bytes, 1000)

    @unittest.skipUnless(shutil.which("clangd"), "clangd is required for the live LSP gate")
    def test_tls08_real_clangd_and_missing_server_fallback(self) -> None:
        self.assertTrue(
            hasattr(ide, "inspect_code_intelligence"),
            "TLS-08 requires a real LSP client with deterministic fallback",
        )
        inspect_code_intelligence = ide.inspect_code_intelligence
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            source = root / "main.cpp"
            source.write_text(
                "int answer() { return 42; }\nint main() { return answer(); }\n",
                encoding="utf-8",
            )
            live = inspect_code_intelligence(root, source, symbol="answer", executable="clangd")
            fallback = inspect_code_intelligence(
                root, source, symbol="answer", executable="missing-runtime-lsp-server",
            )

        self.assertEqual("OK", live["status"])
        self.assertEqual("clangd", live["backend"])
        self.assertGreaterEqual(len(live["matches"]), 2)
        self.assertEqual("OK", fallback["status"])
        self.assertEqual("text-search", fallback["backend"])
        self.assertIn("LSP executable not found", fallback["diagnostic"])


if __name__ == "__main__":
    unittest.main()
