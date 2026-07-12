from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.tools.base import ToolContext, ToolProvider, ToolStatus
from runtime.adapters.tools.browser import BrowserToolProvider
from runtime.adapters.tools.computer import VirtualComputerToolProvider
from runtime.adapters.tools.mcp.provider import McpToolProvider
from runtime.adapters.tools.registry import ToolProviderRegistry
from runtime.services.observability import ObservabilityService
from runtime.adapters.tools.runtime import RuntimeToolProvider
from runtime.services.result_compression import ResultCompressor
from runtime.state.database import StateDatabase
from runtime.adapters.tools.base import ToolResult


class ToolProviderTests(unittest.TestCase):
    def test_browser_provider_keeps_state_and_returns_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            page = root / "page.html"
            page.write_text("<title>Fixture</title><p>Hello browser</p><a href='next.html'>Next</a>", encoding="utf-8")
            (root / "next.html").write_text("<title>Next</title><p>Done</p>", encoding="utf-8")
            provider = BrowserToolProvider(root / "session")
            context = ToolContext("session", root, root / "artifacts")

            opened = provider.execute("open", {"url": page.as_uri()}, context)
            clicked = provider.execute("click", {"text": "Next"}, context)
            artifact_exists = clicked.artifacts[0].path.is_file()

        self.assertEqual(ToolStatus.OK, opened.status)
        self.assertEqual("Fixture", opened.output["title"])
        self.assertEqual("Next", clicked.output["title"])
        self.assertTrue(clicked.artifacts)
        self.assertTrue(artifact_exists)

    def test_virtual_computer_observe_click_type_and_screenshot(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            provider = VirtualComputerToolProvider(root / "computer")
            context = ToolContext("session", root, root / "artifacts")
            provider.execute("create_window", {"title": "Editor", "width": 320, "height": 200}, context)
            provider.execute("click", {"x": 30, "y": 40}, context)
            provider.execute("type", {"text": "hello"}, context)
            observed = provider.execute("observe", {}, context)
            screenshot = provider.execute("screenshot", {}, context)
            screenshot_header = screenshot.artifacts[0].path.read_bytes()[:4]

        self.assertEqual("hello", observed.output["focused_window"]["text"])
        self.assertEqual(ToolStatus.OK, screenshot.status)
        self.assertEqual("image/png", screenshot.artifacts[0].media_type)
        self.assertEqual(b"\x89PNG", screenshot_header)

    def test_unknown_tool_fails_before_side_effect(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            provider = VirtualComputerToolProvider(root / "computer")
            result = provider.execute("unknown", {}, ToolContext("s", root, root / "artifacts"))
        self.assertEqual(ToolStatus.UNSUPPORTED, result.status)

    def test_registry_compresses_large_result_and_preserves_original_artifact(self) -> None:
        class LargeProvider:
            def list_tools(self):
                return ({"name": "large"},)

            def health(self):
                return {"status": "ready"}

            def execute(self, name, arguments, context):
                return __import__("runtime.adapters.tools.base", fromlist=["ToolResult"]).ToolResult(
                    ToolStatus.OK,
                    {"status": "SUCCESS", "path": "report.txt", "rows": [
                        {"id": index, "value": "x" * 100} for index in range(200)
                    ]},
                )

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            registry = ToolProviderRegistry(
                result_compressor=ResultCompressor(min_bytes=1, target_bytes=800),
            )
            registry.register("large", LargeProvider())
            result = registry.execute("large", "large", {}, ToolContext("s", root, root / "artifacts"))

            artifact = result.artifacts[0]
            original = json.loads(artifact.path.read_text(encoding="utf-8"))

        self.assertEqual(ToolStatus.OK, result.status)
        self.assertTrue(result.output["_runtime_compression"]["compressed"])
        self.assertEqual("SUCCESS", result.output["status"])
        self.assertEqual("report.txt", result.output["path"])
        self.assertEqual(200, len(original["rows"]))
        self.assertEqual("application/json", artifact.media_type)

    def test_runtime_and_mcp_facades_share_registry_contract(self) -> None:
        class Executor:
            def execute(self, action):
                return type("Result", (), {
                    "status": "OK", "summary": "read", "data": {"path": action["parameters"]["path"]},
                })()

        class Mcp:
            def list_tools(self):
                return ({"name": "echo", "inputSchema": {"type": "object"}},)

            def call_tool(self, name, arguments, **kwargs):
                return {"content": [{"type": "text", "text": arguments["text"]}], "isError": False}

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            context = ToolContext("s", root, root / "artifacts")
            registry = ToolProviderRegistry()
            registry.register("runtime", RuntimeToolProvider(Executor(), ({"name": "read_file"},)))
            registry.register("fixture", McpToolProvider(Mcp()))
            read = registry.execute("runtime", "read_file", {"path": "README.md"}, context)
            echo = registry.execute("fixture", "echo", {"text": "hello"}, context)

        self.assertEqual(ToolStatus.OK, read.status)
        self.assertEqual("README.md", read.output["path"])
        self.assertEqual("hello", echo.output["content"][0]["text"])
        self.assertEqual(("fixture", "runtime"), registry.names())

    def test_registry_rejects_duplicate_and_unhealthy_provider(self) -> None:
        class Unhealthy:
            def list_tools(self): return ()
            def health(self): return {"status": "unhealthy"}
            def execute(self, name, arguments, context): raise AssertionError("must not execute")

        registry = ToolProviderRegistry()
        registry.register("bad", Unhealthy())
        with self.assertRaises(ValueError):
            registry.register("bad", Unhealthy())
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            result = registry.execute("bad", "anything", {}, ToolContext("s", root, root / "a"))
            self.assertEqual(ToolStatus.BLOCKED, result.status)

    def test_registry_automatically_records_tool_span_on_session_trace(self) -> None:
        class FixtureProvider:
            def list_tools(self): return ({"name": "echo"},)
            def health(self): return {"status": "ready"}
            def execute(self, name, arguments, context):
                return ToolResult(ToolStatus.OK, {"text": arguments["text"]})

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root / "state")
            observability = ObservabilityService(database)
            trace = observability.start_trace("session", operation="runtime.session")
            registry = ToolProviderRegistry(observability=observability)
            registry.register("fixture", FixtureProvider())
            context = ToolContext("session", root, root / "artifacts")

            result = registry.execute("fixture", "echo", {"text": "hello"}, context)
            persisted = observability.get_trace(trace.id)

            self.assertEqual(ToolStatus.OK, result.status)
            tool_spans = [item for item in persisted.spans if item.kind == "tool"]
            self.assertEqual(1, len(tool_spans))
            self.assertEqual(trace.root_span_id, tool_spans[0].parent_span_id)
            self.assertEqual("fixture.echo", tool_spans[0].name)
            self.assertEqual("SUCCESS", tool_spans[0].status)

    def test_provider_hot_reload_schema_change_and_exception_are_observable(self) -> None:
        class Provider:
            def __init__(self, version, fail=False):
                self.version = version
                self.fail = fail

            def list_tools(self):
                return ({"name": "echo", "inputSchema": {
                    "type": "object", "required": [self.version],
                }},)

            def health(self): return {"status": "ready", "version": self.version}

            def execute(self, name, arguments, context):
                if self.fail:
                    raise RuntimeError("provider crashed")
                return ToolResult(ToolStatus.OK, {"version": self.version})

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            registry = ToolProviderRegistry()
            registry.register("hot", Provider("v1"))
            before = registry.tools("hot")
            registry.unregister("hot")
            registry.register("hot", Provider("v2"))
            after = registry.tools("hot")
            reloaded = registry.execute("hot", "echo", {}, ToolContext("s", root, root / "a"))
            registry.unregister("hot")
            registry.register("hot", Provider("v3", fail=True))
            failed = registry.execute("hot", "echo", {}, ToolContext("s", root, root / "a"))

        self.assertNotEqual(before, after)
        self.assertEqual("v2", reloaded.output["version"])
        self.assertEqual(ToolStatus.ERROR, failed.status)
        self.assertIn("provider crashed", failed.message)


if __name__ == "__main__":
    unittest.main()
