from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.formats.claude import CLAUDE_FIELD_INVENTORY, ClaudeFormatAdapter
from runtime.adapters.ports import FormatAdapter
from runtime.ir.models import AgentSpec, ChannelSpec, GoalSpec, HookSpec, MonitorSpec, PluginSpec, ToolProviderSpec, WorkflowGraph, WorkflowSpec


class ClaudeFormatAdapterTests(unittest.TestCase):
    def test_versioned_fixture_matches_normalized_golden(self) -> None:
        root = Path(__file__).resolve().parents[1] / "fixtures" / "claude" / "2.1.177"
        golden = json.loads((root / "golden.json").read_text(encoding="utf-8"))

        result = ClaudeFormatAdapter().compile_root(root)
        actual = {
            "component_kinds": sorted({item.KIND for item in result.components}),
            "component_names": sorted(item.name for item in result.components),
            "unknown_fields": sorted({item.field for item in result.field_reports if item.status == "UNSUPPORTED"
                                      and item.source != "<version-inventory>"}),
        }

        self.assertEqual(golden, actual)

    def test_versioned_plugin_fixture_passes_local_claude_strict_validation(self) -> None:
        executable = shutil.which("claude")
        self.assertIsNotNone(executable, "required local Claude binary is unavailable")
        root = Path(__file__).resolve().parents[1] / "fixtures" / "claude" / "2.1.177-plugin"

        result = subprocess.run(
            [executable, "plugin", "validate", "--strict", str(root)],
            text=True, capture_output=True,
        )

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_adapter_satisfies_format_port(self) -> None:
        self.assertIsInstance(ClaudeFormatAdapter(), FormatAdapter)

    def test_version_inventory_has_one_status_for_every_known_field(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            result = ClaudeFormatAdapter().compile_root(Path(raw_tmp))
        inventory_reports = {item.field: item for item in result.field_reports if item.source == "<version-inventory>"}
        self.assertEqual(set(CLAUDE_FIELD_INVENTORY), set(inventory_reports))

    def test_nested_claude_instructions_compile_with_hierarchical_scope(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "CLAUDE.md").write_text("Root guidance", encoding="utf-8")
            nested = root / "src" / "feature"
            nested.mkdir(parents=True)
            (nested / "CLAUDE.md").write_text("Feature guidance", encoding="utf-8")

            result = ClaudeFormatAdapter().compile_root(root)

        instructions = sorted(
            (item for item in result.components
             if isinstance(item, WorkflowSpec) and item.attributes.get("declaration_type") == "instructions"),
            key=lambda item: item.attributes["path_depth"],
        )
        self.assertEqual(2, len(instructions))
        self.assertEqual([0, 2], [item.attributes["path_depth"] for item in instructions])
        self.assertEqual([30, 32], [item.sources[0].priority for item in instructions])
        self.assertEqual("Feature guidance", instructions[-1].instructions)

    def test_goal_hook_decision_and_mcp_helper_metadata_are_compiled(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            claude = root / ".claude"
            claude.mkdir()
            (claude / "goals.json").write_text(json.dumps({"goals": [{
                "name": "ship", "objective": "Ship release", "completionConditions": [{"type": "tests"}],
                "budget": {"turns": 20}, "deadline": "2026-08-01T00:00:00Z",
                "blockerPolicy": {"mode": "ask"}, "stopPolicy": {"mode": "complete"},
            }]}), encoding="utf-8")
            (root / "hooks.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{
                "type": "command", "command": "verify", "timeout": 12, "async": True,
                "decision": {"allow": False}, "statusMessage": "Verifying",
            }]}]}}), encoding="utf-8")
            (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"docs": {
                "type": "http", "url": "https://example.test/mcp", "authCommand": "auth",
                "headersHelper": "headers", "oauth": {"scopes": ["read"]}, "enabled": True,
            }}}), encoding="utf-8")

            result = ClaudeFormatAdapter().compile_root(root)

        goal = next(item for item in result.components if isinstance(item, GoalSpec))
        self.assertEqual("Ship release", goal.objective)
        self.assertEqual(20, goal.budget["turns"])
        hook = next(item for item in result.components if isinstance(item, HookSpec))
        self.assertEqual(12, hook.timeout_seconds)
        self.assertTrue(hook.decision_policy["async"])
        self.assertEqual({"allow": False}, hook.decision_policy["decision"])
        mcp = next(item for item in result.components if isinstance(item, ToolProviderSpec))
        self.assertEqual("auth", mcp.transport["authCommand"])
        self.assertEqual("headers", mcp.transport["headersHelper"])

    def test_hook_events_have_canonical_and_vendor_extension_identity(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "hooks.json").write_text(json.dumps({"hooks": {
                "PreToolUse": [{"hooks": [{"type": "command", "command": "check"}]}],
                "FutureEvent": [{"hooks": [{"type": "command", "command": "future"}]}],
            }}), encoding="utf-8")

            hooks = [item for item in ClaudeFormatAdapter().compile_root(root).components
                     if isinstance(item, HookSpec)]

        by_event = {item.event: item.attributes["canonical_event"] for item in hooks}
        self.assertEqual("tool.pre", by_event["PreToolUse"])
        self.assertEqual("vendor.claude.futureevent", by_event["FutureEvent"])

    def test_missing_plugin_component_reference_is_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            manifest = root / ".claude-plugin"
            manifest.mkdir()
            (manifest / "plugin.json").write_text(json.dumps({
                "name": "broken", "skills": "./missing-skills", "hooks": "./missing-hooks.json",
            }), encoding="utf-8")

            result = ClaudeFormatAdapter().compile_root(root)

        missing = [item for item in result.diagnostics if item.code == "MISSING_COMPONENT_PATH"]
        self.assertEqual({"skills", "hooks"}, {item.message.split()[0] for item in missing})

    def test_malformed_json_produces_source_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp); plugin = root / ".claude-plugin"; plugin.mkdir()
            (plugin / "plugin.json").write_text("{broken", encoding="utf-8")
            result = ClaudeFormatAdapter().compile_root(root)
        self.assertTrue(any(item.code == "PARSE_ERROR" and "plugin.json" in item.source for item in result.diagnostics))

    def test_rules_settings_and_dynamic_context_are_compiled_without_parse_time_execution(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp); marker = root / "executed"
            rules = root / ".claude" / "rules"; rules.mkdir(parents=True)
            (rules / "python.md").write_text("---\npaths: [src/**/*.py]\n---\nPython rule", encoding="utf-8")
            skill = root / ".claude" / "skills" / "dynamic"; skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(f"---\nname: dynamic\n---\n!`touch {marker}`", encoding="utf-8")
            (root / ".claude" / "settings.json").write_text(json.dumps({
                "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "check"}]}]},
                "mcpServers": {"docs": {"command": "docs"}}, "futureSetting": True,
            }), encoding="utf-8")

            result = ClaudeFormatAdapter().compile_root(root)

        self.assertFalse(marker.exists())
        rule = next(item for item in result.components if isinstance(item, WorkflowSpec) and item.name == "rule-python")
        self.assertEqual(["src/**/*.py"], rule.attributes["paths"])
        self.assertTrue(any(isinstance(item, HookSpec) and item.event == "Stop" for item in result.components))
        self.assertTrue(any(isinstance(item, ToolProviderSpec) and item.name == "docs" for item in result.components))
        self.assertEqual("UNSUPPORTED", next(item.status for item in result.field_reports if item.field == "futureSetting"))

    def test_dynamic_workflow_javascript_meta_compiles_without_running_body(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            workflows = root / ".claude" / "workflows"
            workflows.mkdir(parents=True)
            marker = root / "workflow-body-ran"
            script = workflows / "release.js"
            script.write_text(
                "export const meta = {\n"
                "  name: 'release',\n"
                "  description: 'Release fixture',\n"
                "  whenToUse: 'Use for releases',\n"
                "  phases: [\n"
                "    { title: 'Build', detail: 'Compile artifacts' },\n"
                "    { title: 'Verify', detail: 'Run checks' },\n"
                "  ],\n"
                "}\n"
                f"require('fs').writeFileSync({json.dumps(str(marker))}, 'bad')\n"
                "phase('Build')\nphase('Verify')\nreturn {status: 'ok'}\n",
                encoding="utf-8",
            )

            result = ClaudeFormatAdapter().compile_root(root)

        workflow = next(item for item in result.components if isinstance(item, WorkflowGraph))
        self.assertEqual("release", workflow.name)
        self.assertEqual(("Build", "Verify"), tuple(item["title"] for item in workflow.nodes))
        self.assertEqual("Release fixture", workflow.attributes["description"])
        self.assertEqual("Use for releases", workflow.attributes["when_to_use"])
        self.assertEqual(".claude/workflows/release.js", workflow.attributes["script_path"])
        self.assertIn("phase('Build')", workflow.attributes["script"])
        self.assertFalse(marker.exists())

    def test_dynamic_workflow_nonliteral_meta_times_out_as_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            workflows = root / ".claude" / "workflows"
            workflows.mkdir(parents=True)
            (workflows / "invalid.js").write_text(
                "export const meta = { name: 'invalid', get phases() { while (true) {} } }\n",
                encoding="utf-8",
            )
            result = ClaudeFormatAdapter().compile_root(root)

        self.assertFalse(any(isinstance(item, WorkflowGraph) for item in result.components))
        self.assertTrue(any(item.code == "WORKFLOW_META_ERROR" and "timed out" in item.message
                            for item in result.diagnostics))

    def test_local_claude_2_1_177_required_surface_is_frozen(self) -> None:
        executable = shutil.which("claude")
        self.assertIsNotNone(executable, "required local Claude binary is unavailable")
        version = subprocess.run([executable, "--version"], text=True, capture_output=True, check=True).stdout
        help_text = subprocess.run([executable, "--help"], text=True, capture_output=True, check=True).stdout

        self.assertIn("2.1.177", version)
        for surface in ("--resume", "--fork-session", "--worktree", "--plugin-dir", "--mcp-config", "agents", "plugin", "workflows"):
            with self.subTest(surface=surface):
                self.assertIn(surface, help_text)

    def test_complete_observed_fixture_compiles_with_field_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "CLAUDE.md").write_text("Project instructions", encoding="utf-8")
            skill = root / ".claude" / "skills" / "build"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: build\ndescription: Build release\ncontext: fork\nagent: reviewer\nallowed-tools: [Read, Bash]\nfuture-field: kept\n---\nBuild instructions",
                encoding="utf-8",
            )
            (skill / "script.sh").write_text("echo build", encoding="utf-8")
            commands = root / ".claude" / "commands"
            commands.mkdir(parents=True)
            (commands / "deploy.md").write_text("---\nargument-hint: env\n---\nDeploy $ARGUMENTS", encoding="utf-8")
            agents = root / ".claude" / "agents"
            agents.mkdir(parents=True)
            (agents / "reviewer.md").write_text(
                "---\nname: reviewer\nmodel: sonnet\ntools: [Read]\nskills: [build]\nmemory: project\nbackground: true\n---\nReview",
                encoding="utf-8",
            )
            plugin = root / ".claude-plugin"
            plugin.mkdir()
            (plugin / "plugin.json").write_text(json.dumps({
                "name": "fixture", "version": "1.0", "skills": "./.claude/skills", "hooks": "./hooks.json",
                "mcpServers": {"docs": {"command": "docs-server"}}, "futurePlugin": True,
            }), encoding="utf-8")
            (root / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "check"}]}]}}), encoding="utf-8")
            (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"remote": {"type": "http", "url": "https://example.test/mcp"}}}), encoding="utf-8")
            workflows = root / ".claude" / "workflows"
            workflows.mkdir(parents=True)
            (workflows / "release.js").write_text(
                "export const meta = { name: 'release', description: 'Release', "
                "phases: [{ title: 'Build', detail: 'Build release' }] }\n"
                "phase('Build')\nreturn {status: 'ok'}\n",
                encoding="utf-8",
            )
            (root / ".claude" / "monitors.json").write_text(json.dumps({"monitors": [{"name": "watch", "command": ["tail", "-f"], "persistent": True}]}), encoding="utf-8")
            (root / ".claude" / "channels.json").write_text(json.dumps({"channels": [{"name": "brief", "routing": {"agent": "reviewer"}}]}), encoding="utf-8")

            result = ClaudeFormatAdapter().compile_root(root)

        kinds = {type(item) for item in result.components}
        self.assertTrue({WorkflowSpec, WorkflowGraph, AgentSpec, PluginSpec, HookSpec, ToolProviderSpec, MonitorSpec, ChannelSpec}.issubset(kinds))
        build = next(item for item in result.components if isinstance(item, WorkflowSpec) and item.name == "build")
        self.assertEqual("Build instructions", build.instructions)
        self.assertIn("future-field", build.extensions["claude"]["unknown"])
        self.assertIn("script.sh", build.attributes["supporting_files"])
        reports = {(item.source, item.field): item for item in result.field_reports}
        self.assertEqual(len(result.field_reports), len(reports))
        unknown = next(item for item in result.field_reports if item.field == "future-field")
        self.assertEqual("UNSUPPORTED", unknown.status)
        self.assertFalse(result.unreported_fields)


if __name__ == "__main__":
    unittest.main()
