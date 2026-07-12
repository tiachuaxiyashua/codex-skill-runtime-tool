from __future__ import annotations

import json
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.formats.codex import CODEX_EXPERIMENTAL_FIELD_INVENTORY, CODEX_FIELD_INVENTORY, CodexFormatAdapter
from runtime.adapters.ports import FormatAdapter
from runtime.ir.models import HookSpec, PluginSpec, ToolProviderSpec, WorkflowSpec


class CodexFormatAdapterTests(unittest.TestCase):
    def test_versioned_fixture_matches_normalized_golden(self) -> None:
        root = Path(__file__).resolve().parents[1] / "fixtures" / "codex" / "0.142.4"
        golden = json.loads((root / "golden.json").read_text(encoding="utf-8"))

        result = CodexFormatAdapter().compile_root(root)
        actual = {
            "component_kinds": sorted({item.KIND for item in result.components}),
            "component_names": sorted(item.name for item in result.components),
            "experimental_inventory": sorted(item.field for item in result.field_reports
                                               if item.source == "<experimental-version-inventory>"),
            "unknown_fields": sorted({item.field for item in result.field_reports if item.status == "UNSUPPORTED"
                                      and not item.source.startswith("<")}),
        }

        self.assertEqual(golden, actual)

    def test_app_server_discovers_versioned_skill_with_equivalent_interface(self) -> None:
        executable = shutil.which("codex")
        self.assertIsNotNone(executable, "required local Codex binary is unavailable")
        root = Path(__file__).resolve().parents[1] / "fixtures" / "codex" / "0.142.4"
        requests = (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"clientInfo": {"name": "runtime-format-test", "version": "1"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "skills/extraRoots/set",
             "params": {"extraRoots": [str(root / "skills")]}},
            {"jsonrpc": "2.0", "id": 3, "method": "skills/list",
             "params": {"cwds": [str(root)], "forceReload": True}},
        )

        process = subprocess.Popen(
            [executable, "app-server", "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1,
        )
        responses = {}
        lines = []
        try:
            for request in requests:
                process.stdin.write(json.dumps(request) + "\n")
                process.stdin.flush()
            deadline = time.monotonic() + 15
            while set(responses) != {1, 2, 3} and time.monotonic() < deadline:
                ready, _, _ = select.select([process.stdout], [], [], 0.5)
                if not ready:
                    continue
                line = process.stdout.readline()
                if not line:
                    break
                lines.append(line)
                payload = json.loads(line)
                if payload.get("id") in {1, 2, 3}:
                    responses[payload["id"]] = payload
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        process.stdin.close()
        process.stdout.close()
        process.stderr.close()
        self.assertEqual({1, 2, 3}, set(responses), "".join(lines))
        entries = responses[3]["result"]["data"]
        fixture_entry = next(item for item in entries if Path(item["cwd"]) == root)
        skill = next(item for item in fixture_entry["skills"] if item["name"] == "hybrid")
        compiled = next(item for item in CodexFormatAdapter().compile(({
            "root": str(root), "scope": "user",
        },)) if item.name == "hybrid")
        self.assertEqual(compiled.attributes["description"], skill["description"])
        self.assertEqual(compiled.attributes["interface"]["display_name"], skill["interface"]["displayName"])
        self.assertEqual(compiled.sources[0].scope, skill["scope"])
        self.assertTrue(skill["enabled"])

    def test_adapter_satisfies_format_port(self) -> None:
        self.assertIsInstance(CodexFormatAdapter(), FormatAdapter)

    def test_version_inventory_has_one_status_for_every_known_field(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            result = CodexFormatAdapter().compile_root(Path(raw_tmp))
        inventory_reports = {item.field: item for item in result.field_reports if item.source == "<version-inventory>"}
        self.assertEqual(set(CODEX_FIELD_INVENTORY), set(inventory_reports))

    def test_experimental_inventory_is_distinct_from_stable(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            result = CodexFormatAdapter().compile_root(Path(raw_tmp))
        stable = {item.field for item in result.field_reports if item.source == "<version-inventory>"}
        experimental = {
            item.field for item in result.field_reports
            if item.source == "<experimental-version-inventory>" and item.stability == "EXPERIMENTAL"
        }
        self.assertEqual(set(CODEX_FIELD_INVENTORY), stable)
        self.assertEqual(set(CODEX_EXPERIMENTAL_FIELD_INVENTORY), experimental)
        self.assertFalse(stable & experimental)

    def test_missing_plugin_reference_and_disabled_input_are_observable(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            plugin = root / ".codex-plugin"
            plugin.mkdir()
            (plugin / "plugin.json").write_text(json.dumps({
                "name": "broken", "hooks": "./missing-hooks.json", "skills": "./missing-skills",
            }), encoding="utf-8")
            adapter = CodexFormatAdapter()
            result = adapter.compile_root(root)
            disabled_components = adapter.compile(({
                "root": str(root), "scope": "user", "priority": 10, "enabled": False,
            },))

        self.assertEqual(2, len([item for item in result.diagnostics if item.code == "MISSING_COMPONENT_PATH"]))
        self.assertTrue(disabled_components)
        self.assertTrue(all(source.scope == "user" and source.priority == 10 and not source.enabled
                            for item in disabled_components for source in item.sources))

    def test_every_report_uses_compatibility_status(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp); skill = root / "skills" / "x"; skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: x\nunknown: value\n---\nX", encoding="utf-8")
            result = CodexFormatAdapter().compile_root(root)
        self.assertTrue(result.field_reports)
        self.assertTrue(all(item.status in {"SUPPORTED", "DEGRADED", "UNSUPPORTED"} for item in result.field_reports))

    def test_plugin_hook_apps_and_profile_config_remain_observable(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp); plugin = root / ".codex-plugin"; plugin.mkdir()
            hooks = root / "hooks.json"
            hooks.write_text(json.dumps({"hooks": {"AfterToolUse": [{"matcher": "shell", "handler": {"command": "check"}}]}}), encoding="utf-8")
            (plugin / "plugin.json").write_text(json.dumps({
                "name": "fixture", "hooks": "./hooks.json", "apps": [{"name": "dashboard", "resource": "ui.html"}],
                "interface": {"displayName": "Fixture"},
            }), encoding="utf-8")
            codex = root / ".codex"; codex.mkdir()
            (codex / "config.toml").write_text('[profiles.fast]\nmodel = "gpt-test"\nmodel_reasoning_effort = "low"\n', encoding="utf-8")

            result = CodexFormatAdapter().compile_root(root)

        self.assertTrue(any(isinstance(item, HookSpec) and item.event == "AfterToolUse" for item in result.components))
        plugin_ir = next(item for item in result.components if isinstance(item, PluginSpec))
        self.assertEqual("dashboard", plugin_ir.attributes["apps"][0]["name"])
        config = next(item for item in result.components if isinstance(item, WorkflowSpec) and item.name == "config")
        self.assertEqual("gpt-test", config.attributes["profiles"]["fast"]["model"])
        hook = next(item for item in result.components if isinstance(item, HookSpec))
        self.assertEqual("tool.post", hook.attributes["canonical_event"])
    def test_codex_fixture_compiles_interfaces_config_plugin_and_unknown_fields(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "AGENTS.md").write_text("Root guidance", encoding="utf-8")
            nested = root / "src"; nested.mkdir(); (nested / "AGENTS.md").write_text("Nested guidance", encoding="utf-8")
            skill = root / "skills" / "build"; (skill / "agents").mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: build\ndescription: Build\nfuture: kept\n---\nBuild it", encoding="utf-8")
            (skill / "agents" / "openai.yaml").write_text(
                "interface:\n  display_name: Build\n  short_description: Build things\n  default_prompt: Build now\n  icon_small: ./small.png\n",
                encoding="utf-8",
            )
            codex = root / ".codex"; codex.mkdir()
            (codex / "config.toml").write_text('model = "gpt-test"\n[profiles.fast]\nmodel_reasoning_effort = "low"\nfuture_option = true\n', encoding="utf-8")
            (codex / "requirements.toml").write_text('allowed_models = ["gpt-test"]\n', encoding="utf-8")
            plugin = root / ".codex-plugin"; plugin.mkdir()
            (plugin / "plugin.json").write_text(json.dumps({
                "name": "fixture", "version": "1.0", "skills": "./skills", "hooks": "./hooks.json",
                "mcp": {"docs": {"command": "docs"}}, "apps": [{"name": "dashboard"}],
                "dependencies": [{"name": "base", "version": ">=1"}],
                "interface": {"displayName": "Fixture"}, "futurePlugin": 1,
            }), encoding="utf-8")

            result = CodexFormatAdapter().compile_root(root)

        self.assertTrue(any(isinstance(item, PluginSpec) for item in result.components))
        self.assertTrue(any(isinstance(item, ToolProviderSpec) for item in result.components))
        build = next(item for item in result.components if isinstance(item, WorkflowSpec) and item.name == "build")
        self.assertEqual("Build", build.attributes["interface"]["display_name"])
        self.assertIn("future", build.extensions["codex"]["unknown"])
        self.assertEqual(2, len([item for item in result.components if isinstance(item, WorkflowSpec) and item.attributes.get("declaration_type") == "instructions"]))
        self.assertFalse(result.unreported_fields)
        unknown = next(item for item in result.field_reports if item.field == "futurePlugin")
        self.assertEqual("UNSUPPORTED", unknown.status)

    def test_local_codex_stable_and_experimental_schemas_are_separate(self) -> None:
        executable = shutil.which("codex")
        self.assertIsNotNone(executable, "required local Codex binary is unavailable")
        version = subprocess.run([executable, "--version"], text=True, capture_output=True, check=True).stdout
        self.assertIn("0.142.4", version)
        with tempfile.TemporaryDirectory() as raw_tmp:
            stable = Path(raw_tmp) / "stable"; experimental = Path(raw_tmp) / "experimental"
            subprocess.run([executable, "app-server", "generate-json-schema", "--out", str(stable)], check=True)
            subprocess.run([executable, "app-server", "generate-json-schema", "--experimental", "--out", str(experimental)], check=True)
            stable_files = {path.relative_to(stable).as_posix() for path in stable.rglob("*.json")}
            experimental_files = {path.relative_to(experimental).as_posix() for path in experimental.rglob("*.json")}
        self.assertEqual(267, len(stable_files))
        self.assertEqual(335, len(experimental_files))
        self.assertIn("v2/ProcessSpawnParams.json", experimental_files - stable_files)


if __name__ == "__main__":
    unittest.main()
