from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.hosts.base import HostTurnRequest
from runtime.adapters.hosts.claude_code import ClaudeCodeHostAdapter, ClaudeStreamRunner


class ClaudeHostContinuityDifferentialTests(unittest.TestCase):
    def test_local_claude_two_turn_resume_keeps_native_session(self) -> None:
        executable = shutil.which("claude")
        self.assertIsNotNone(executable, "required local Claude binary is unavailable")
        auth = subprocess.run([executable, "auth", "status"], text=True, capture_output=True, check=True)
        self.assertTrue(json.loads(auth.stdout)["loggedIn"], "Claude live continuity requires local login")
        with tempfile.TemporaryDirectory() as raw_tmp:
            host = ClaudeCodeHostAdapter(executable=executable, runner=ClaudeStreamRunner(timeout_seconds=60))
            session_id = str(uuid.uuid4())
            session = host.start({"cwd": str(Path(raw_tmp)), "model": "sonnet", "permission_mode": "dontAsk"},
                                 native_session_id=session_id)
            first = host.turn(session, HostTurnRequest("Reply with exactly ONE."))
            second = host.turn(first.session, HostTurnRequest("Reply with exactly TWO."))

        self.assertEqual("ONE", _normalized_reply(first.text))
        self.assertEqual("TWO", _normalized_reply(second.text))
        self.assertEqual(session_id, first.session.native_session_id)
        self.assertEqual(session_id, second.session.native_session_id)
        self.assertGreater(first.usage.get("input_tokens", 0), 0)
        self.assertGreater(second.usage.get("input_tokens", 0), 0)
        self.assertEqual("SUCCESS", second.status)


def _normalized_reply(value: str) -> str:
    return value.strip().rstrip(".!。！").strip().upper()


if __name__ == "__main__":
    unittest.main()
