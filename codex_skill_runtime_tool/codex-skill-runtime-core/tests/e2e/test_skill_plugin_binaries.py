from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.formats.claude import ClaudeFormatAdapter
from runtime.hooks import HookDispatcher
from runtime.ir.models import PluginSpec, WorkflowSpec
from runtime.loaders import SkillRepositoryLoader
from runtime.session import RuntimeSession
from runtime.tool_executor import ToolExecutor


class SkillPluginBinaryTests(unittest.TestCase):
    def test_plugin_skill_script_and_binary_execute_with_error_propagation(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            plugin = root / "plugin"
            manifest = plugin / ".claude-plugin"
            skill = plugin / "skills" / "fixture"
            binary = plugin / "bin"
            manifest.mkdir(parents=True); skill.mkdir(parents=True); binary.mkdir(parents=True)
            (manifest / "plugin.json").write_text(json.dumps({
                "name": "fixture", "version": "1.0", "skills": "./skills", "bin": "./bin",
            }), encoding="utf-8")
            (skill / "SKILL.md").write_text(
                "---\nname: fixture\ndescription: binary fixture\nallowed-tools: [Bash]\n---\nRun scripts.",
                encoding="utf-8",
            )
            success = skill / "success.sh"
            failure = binary / "failure.sh"
            success.write_text("#!/bin/sh\nprintf 'PLUGIN_BINARY_OK\\n'\n", encoding="utf-8")
            failure.write_text("#!/bin/sh\nprintf 'PLUGIN_BINARY_ERROR\\n' >&2\nexit 7\n", encoding="utf-8")
            os.chmod(success, 0o755); os.chmod(failure, 0o755)

            compilation = ClaudeFormatAdapter().compile_root(plugin)
            loader = SkillRepositoryLoader(root, additional_dirs=(plugin,))
            document = loader.load_skill("fixture:fixture")
            support = loader.skill_support_files(document)
            session = RuntimeSession(root, "plugin-binary")
            executor = ToolExecutor(
                project_root=root, hooks=HookDispatcher([], root), session=session,
                assume_yes=True, allowed_tools=["Bash"], plugin_root=plugin,
            )
            ok = executor.execute({"tool": "Bash", "parameters": {"command": str(success)}})
            failed = executor.execute({"tool": "Bash", "parameters": {"command": str(failure)}})

        plugin_spec = next(item for item in compilation.components if isinstance(item, PluginSpec))
        workflow = next(item for item in compilation.components if isinstance(item, WorkflowSpec))
        self.assertIn("bin", plugin_spec.components)
        self.assertIn("success.sh", workflow.attributes["supporting_files"])
        self.assertEqual(
            (success.resolve(),), tuple(path.resolve() for path in support if path.name == "success.sh"),
        )
        self.assertEqual("OK", ok.status)
        self.assertIn("PLUGIN_BINARY_OK", ok.data["stdout"])
        self.assertEqual("ERROR", failed.status)
        self.assertEqual(7, failed.data["returncode"])
        self.assertIn("PLUGIN_BINARY_ERROR", failed.data["stderr"])


if __name__ == "__main__":
    unittest.main()
