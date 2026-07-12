from __future__ import annotations

import contextlib
import io
import sys
import unittest
import json
import tempfile
import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime import __version__
from runtime.universal_cli import main


class CLIVersionTests(unittest.TestCase):
    def test_default_state_root_is_project_local_and_explicit_root_wins(self) -> None:
        from runtime.state_paths import runtime_state_root

        with tempfile.TemporaryDirectory() as raw_tmp:
            project = Path(raw_tmp) / "project"
            explicit = Path(raw_tmp) / "explicit"
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("SKILL_RUNTIME_STATE_ROOT", None)
                self.assertEqual((project / ".skill-runtime" / "state").resolve(),
                                 runtime_state_root(project))
            with patch.dict(os.environ, {"SKILL_RUNTIME_STATE_ROOT": str(explicit)}):
                self.assertEqual(explicit.resolve(), runtime_state_root(project))

    def test_global_version_does_not_require_a_subcommand(self) -> None:
        output = io.StringIO()
        with self.assertRaises(SystemExit) as raised, contextlib.redirect_stdout(output):
            main(["--version"])
        self.assertEqual(0, raised.exception.code)
        self.assertEqual(f"skill-runtime {__version__}\n", output.getvalue())

    def test_doctor_and_retention_use_configured_state_root(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = main(["--root", raw_tmp, "--runtime-state-root", raw_tmp, "doctor",
                             "--capacity-warning-bytes", "99999999"])
            report = json.loads(output.getvalue())
            self.assertIn(code, {0, 1})
            self.assertIn(report["status"], {"PASS", "WARN"})

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = main(["--root", raw_tmp, "--runtime-state-root", raw_tmp, "retention",
                             "--older-than-days", "30", "--dry-run"])
            value = json.loads(output.getvalue())
            self.assertEqual(0, code)
            self.assertTrue(value["dry_run"])

    def test_default_runtime_uses_unified_host_composition_and_legacy_is_explicit(self) -> None:
        from runtime.adapters.ports import AdapterCategory
        from runtime.codex_cli import CodexCLI
        from runtime.services.host_executor import HostConversationExecutor
        from runtime.universal_cli import RuntimeConfig, _runtime_from_config

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            base = RuntimeConfig(root=root, target_workspace=root, skill_repos=(root,),
                                 runtime_state_root=root / "state", dry_run=True)
            runtime = _runtime_from_config(base)
            legacy = _runtime_from_config(replace(base, execution_engine="legacy"))
            try:
                self.assertIsInstance(runtime.codex, HostConversationExecutor)
                self.assertEqual(("claude-code", "codex"),
                                 runtime.composition.adapters.names(AdapterCategory.FORMAT))
                self.assertEqual(("anthropic-messages", "openai-responses"),
                                 runtime.composition.adapters.names(AdapterCategory.MODEL_PROVIDER))
                self.assertEqual(("codex-app-server",),
                                 runtime.composition.adapters.names(AdapterCategory.HOST))
                self.assertIsNotNone(runtime.tool_executor_wrapper)
                self.assertIsInstance(legacy.codex, CodexCLI)
                self.assertIsNone(legacy.composition)
            finally:
                runtime.close()
                legacy.close()

    def test_host_composition_uses_configured_codex_timeout(self) -> None:
        from runtime.universal_cli import RuntimeConfig, _runtime_from_config

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            runtime = _runtime_from_config(RuntimeConfig(
                root=root, target_workspace=root, skill_repos=(root,), runtime_state_root=root / "state",
                codex_env={"SKILL_RUNTIME_CODEX_TIMEOUT_SECONDS": "731"}, dry_run=True,
            ))
            try:
                self.assertEqual(731, runtime.composition.model_executor.conversations.hosts[
                    "codex-app-server"
                ].timeout_seconds)
            finally:
                runtime.close()

    def test_host_composition_projects_configured_model_context_window(self) -> None:
        from runtime.composition import _configured_context_window

        self.assertEqual(65536, _configured_context_window(
            {"SKILL_RUNTIME_MODEL_CONTEXT_WINDOW": "65536"}, (),
        ))
        self.assertEqual(32768, _configured_context_window(
            {}, ('model_context_window=32768',),
        ))
        self.assertEqual(0, _configured_context_window({}, ('model="gpt"',)))
        with self.assertRaises(ValueError):
            _configured_context_window({"SKILL_RUNTIME_MODEL_CONTEXT_WINDOW": "invalid"}, ())

    def test_runtime_worker_command_preserves_global_configuration(self) -> None:
        from runtime.universal_cli import _hook_worker_command, _worker_command

        command = _worker_command([
            "core_cli.py", "--runtime-env", "config/skill-runtime.env",
            "--runtime-state-root", "state", "runtime-mcp",
        ])

        self.assertEqual(sys.executable, command[0])
        self.assertEqual("runtime-worker", command[-1])
        self.assertIn("config/skill-runtime.env", command)

        installed = _worker_command([
            "C:/runtime/Scripts/skill-runtime.exe", "--runtime-state-root", "state", "runtime-mcp",
        ])
        self.assertEqual("C:/runtime/Scripts/skill-runtime.exe", installed[0])
        self.assertNotIn(sys.executable, installed)

        hook = _hook_worker_command([
            "core_cli.py", "--runtime-env", "config/skill-runtime.env",
            "--runtime-state-root", "state", "run", "/fixture", "argument",
        ])
        self.assertEqual(sys.executable, hook[0])
        self.assertEqual("runtime-hook-worker", hook[-1])
        self.assertNotIn("/fixture", hook)

        installed_hook = _hook_worker_command([
            "C:/runtime/Scripts/skill-runtime.exe", "--runtime-state-root", "state", "chat", "hello",
        ])
        self.assertEqual("C:/runtime/Scripts/skill-runtime.exe", installed_hook[0])
        self.assertEqual("runtime-hook-worker", installed_hook[-1])

    def test_business_gate_excludes_release_compatibility_suite(self) -> None:
        from runtime.universal_cli import _gate_suite_names

        self.assertEqual(
            ("unit", "contract", "integration", "characterization", "e2e"),
            _gate_suite_names("business-gate"),
        )
        self.assertEqual(
            ("unit", "contract", "integration", "characterization", "e2e", "release"),
            _gate_suite_names("release-gate"),
        )


if __name__ == "__main__":
    unittest.main()
