from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path


class ClaudeCompactionLiveTests(unittest.TestCase):
    """HOK-06 pre/post compact payload and resume continuity on Claude 2.1.177."""

    def test_manual_compaction_emits_pre_post_payload_and_preserves_session(self) -> None:
        executable = shutil.which("claude")
        self.assertIsNotNone(executable, "Claude Code is required for the live compaction gate")
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            log = root / "compact-hooks.jsonl"
            hook = root / "hook.py"
            hook.write_text(
                "import json,sys\n"
                "from pathlib import Path\n"
                "payload=json.load(sys.stdin)\n"
                "with Path(sys.argv[1]).open('a',encoding='utf-8') as f:\n"
                " f.write(json.dumps(payload,sort_keys=True)+'\\n')\n",
                encoding="utf-8",
            )
            command = f"{sys.executable} {hook} {log}"
            settings = root / "settings.json"
            settings.write_text(json.dumps({"hooks": {
                "PreCompact": [{"hooks": [{"type": "command", "command": command}]}],
                "PostCompact": [{"hooks": [{"type": "command", "command": command}]}],
            }}), encoding="utf-8")
            session_id = str(uuid.uuid4())

            context = " ".join(f"context-{index:03d}" for index in range(400))
            first = self._run(executable, root, settings, [
                "--session-id", session_id,
                "Remember the exact token COMPACT_CONTINUITY_OK and reply with exactly READY. " + context,
            ])
            for index in range(3):
                self._run(executable, root, settings, [
                    "--resume", session_id,
                    f"Continuity setup turn {index + 1}. Reply with exactly ACK{index + 1}.",
                ])
            compact = self._run(executable, root, settings, ["--resume", session_id, "/compact"])
            resumed = self._run(executable, root, settings, [
                "--resume", session_id,
                "Reply with only the exact token I asked you to remember before compaction.",
            ])
            payloads = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

        self.assertIn("READY", first["result"])
        self.assertEqual(session_id, first["session_id"])
        self.assertEqual(session_id, resumed["session_id"])
        self.assertIn("COMPACT_CONTINUITY_OK", resumed["result"])
        by_event = {payload["hook_event_name"]: payload for payload in payloads}
        self.assertEqual(
            {"PreCompact", "PostCompact"}, set(by_event),
            f"compact={compact!r}; payloads={payloads!r}",
        )
        self.assertEqual("manual", by_event["PreCompact"]["trigger"])
        self.assertEqual("manual", by_event["PostCompact"]["trigger"])
        self.assertEqual(session_id, by_event["PreCompact"]["session_id"])
        self.assertEqual(session_id, by_event["PostCompact"]["session_id"])
        self.assertIn("COMPACT_CONTINUITY_OK", by_event["PostCompact"]["compact_summary"])
        self.assertEqual(
            by_event["PreCompact"]["transcript_path"],
            by_event["PostCompact"]["transcript_path"],
        )
        self.assertFalse(compact.get("is_error", False))

    @staticmethod
    def _run(executable: str, root: Path, settings: Path, tail):
        completed = subprocess.run(
            [
                executable, "-p", "--model", "sonnet", "--permission-mode", "dontAsk",
                "--settings", str(settings), "--include-hook-events", "--output-format", "json", *tail,
            ],
            cwd=root, text=True, capture_output=True, timeout=120, check=False,
        )
        if completed.returncode != 0:
            raise AssertionError(completed.stdout + completed.stderr)
        return json.loads(completed.stdout)


if __name__ == "__main__":
    unittest.main()
