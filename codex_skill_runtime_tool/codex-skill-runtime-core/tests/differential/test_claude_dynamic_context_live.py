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

from runtime.frontmatter import read_markdown_document
from runtime.prompts import DynamicContextError, render_markdown_body


class ClaudeDynamicContextLiveTests(unittest.TestCase):
    """FMT-07 black-box differential against the installed Claude Code 2.1.177."""

    def test_dynamic_context_executes_on_invocation_and_exposes_command_failure(self) -> None:
        executable = shutil.which("claude")
        self.assertIsNotNone(executable, "Claude Code is required for the live dynamic-context gate")
        auth = subprocess.run([executable, "auth", "status"], text=True, capture_output=True, check=True)
        self.assertTrue(json.loads(auth.stdout)["loggedIn"])

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            ok = self._write_skill(
                root,
                "dynamic-ok",
                "The required success token is [!`printf DYNAMIC_OK`].",
            )
            failed = self._write_skill(
                root,
                "dynamic-fail",
                "Before\n!`false`\nAfter",
            )
            unused_marker = root / "unused-executed"
            self._write_skill(
                root,
                "dynamic-unused",
                f"Unused token [!`touch {unused_marker}; printf UNUSED`].",
            )

            native_ok = self._run_skill(executable, root, "/dynamic-ok")
            native_failed = self._run_skill(executable, root, "/dynamic-fail")

            runtime_ok = render_markdown_body(
                document=read_markdown_document(ok), arguments="", project_root=root,
            )
            with self.assertRaisesRegex(DynamicContextError, "exit=1"):
                render_markdown_body(document=read_markdown_document(failed), arguments="", project_root=root)

        self.assertTrue(any("DYNAMIC_OK" in item for item in native_ok["injected_texts"]))
        self.assertTrue(any("Shell command failed" in item for item in native_failed["errors"]))
        self.assertEqual([], native_failed["injected_texts"])
        self.assertIn("DYNAMIC_OK", runtime_ok)
        self.assertFalse(unused_marker.exists(), "Claude executed unused dynamic context during discovery")

    @staticmethod
    def _write_skill(root: Path, name: str, body: str) -> Path:
        path = root / ".claude" / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"---\nname: {name}\ndescription: Live dynamic context fixture\n---\n{body}\n",
            encoding="utf-8",
        )
        return path

    @staticmethod
    def _run_skill(executable: str, root: Path, invocation: str):
        completed = subprocess.run(
            [
                executable, "-p", "--model", "sonnet", "--permission-mode", "dontAsk",
                "--tools", "Skill,Bash", "--allowed-tools", "Bash(*)",
                "--output-format", "stream-json", "--verbose", invocation,
            ],
            cwd=root, text=True, capture_output=True, timeout=90, check=False,
        )
        if completed.returncode != 0:
            raise AssertionError(completed.stdout + completed.stderr)
        events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        injected_texts = []
        errors = []
        for event in events:
            content = event.get("message", {}).get("content")
            if isinstance(content, list):
                injected_texts.extend(
                    item.get("text", "") for item in content
                    if isinstance(item, dict) and item.get("type") == "text"
                )
            elif isinstance(content, str) and "local-command-stderr" in content:
                errors.append(content)
        return {"events": events, "injected_texts": injected_texts, "errors": errors}


if __name__ == "__main__":
    unittest.main()
