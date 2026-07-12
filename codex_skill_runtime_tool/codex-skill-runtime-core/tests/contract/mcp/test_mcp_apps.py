from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runtime.adapters.tools.base import ToolArtifact, ToolContext, ToolStatus
from runtime.adapters.tools.mcp.apps import McpAppsBridge
from runtime.adapters.tools.mcp.provider import McpToolProvider


class FixtureSession:
    def list_tools(self):
        return ({
            "name": "show_report",
            "inputSchema": {"type": "object"},
            "_meta": {"ui/resourceUri": "ui://reports/main"},
        },)

    def list_resources(self):
        return ({"uri": "ui://reports/main", "name": "Report", "mimeType": "text/html"},)

    def read_resource(self, uri):
        return {"contents": ({"uri": uri, "mimeType": "text/html", "text": "<main>Report</main>"},)}

    def call_tool(self, name, arguments, progress_token=None):
        return {
            "content": ({"type": "text", "text": "ready"},),
            "structuredContent": {"report": "ready"},
            "_meta": {"ui/messages": ({"type": "status", "text": "rendered"},)},
            "artifactRefs": ({"id": "report-json"},),
        }


class McpAppsTests(unittest.TestCase):
    def test_ui_and_headless_projection_preserve_tool_outcome(self) -> None:
        context = ToolContext("session", Path.cwd(), Path(tempfile.gettempdir()))
        ui_provider = McpToolProvider(FixtureSession(), apps=McpAppsBridge(ui_capable=True))
        headless_provider = McpToolProvider(FixtureSession(), apps=McpAppsBridge(ui_capable=False))

        ui_result = ui_provider.execute("show_report", {}, context)
        headless_result = headless_provider.execute("show_report", {}, context)
        ui_event = next(event for event in ui_result.events if event["type"] == "mcp.app.presentation")
        headless_event = next(event for event in headless_result.events if event["type"] == "mcp.app.presentation")

        self.assertEqual(ToolStatus.OK, ui_result.status)
        self.assertEqual(ToolStatus.OK, headless_result.status)
        self.assertEqual("SUPPORTED", ui_event["status"])
        self.assertEqual("DEGRADED", headless_event["status"])
        self.assertEqual("ui://reports/main", ui_event["resource"]["uri"])
        self.assertEqual("<main>Report</main>", ui_event["resource"]["contents"][0]["text"])
        self.assertEqual(({"type": "status", "text": "rendered"},), ui_event["messages"])
        self.assertEqual(({"id": "report-json"},), headless_event["artifact_refs"])

    def test_ui_resource_failure_degrades_presentation_not_tool_outcome(self) -> None:
        class BrokenResourceSession(FixtureSession):
            def read_resource(self, uri):
                raise RuntimeError("UI unavailable")

        context = ToolContext("session", Path.cwd(), Path(tempfile.gettempdir()))
        provider = McpToolProvider(BrokenResourceSession(), apps=McpAppsBridge(ui_capable=True))

        result = provider.execute("show_report", {}, context)
        presentation = next(event for event in result.events if event["type"] == "mcp.app.presentation")

        self.assertEqual(ToolStatus.OK, result.status)
        self.assertEqual("DEGRADED", presentation["status"])
        self.assertIn("UI unavailable", presentation["error"])


if __name__ == "__main__":
    unittest.main()
