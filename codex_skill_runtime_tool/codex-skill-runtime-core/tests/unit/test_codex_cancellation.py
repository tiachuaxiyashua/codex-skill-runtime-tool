from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.codex_cli import CodexCLI
from runtime.runtime import CodexSkillRuntime


class FakeProcess:
    def __init__(self) -> None:
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True


class CodexCancellationTests(unittest.TestCase):
    def test_cancel_session_terminates_only_registered_session_processes(self) -> None:
        first = FakeProcess()
        second = FakeProcess()
        cli = CodexCLI()
        cli.register_session("session-a")
        cli.register_session("session-b")
        cli._register_process("session-a", first)
        cli._register_process("session-b", second)

        cancelled = cli.cancel_session("session-a")

        self.assertTrue(cancelled)
        self.assertTrue(first.terminated)
        self.assertFalse(second.terminated)
        self.assertFalse(cli.cancel_session("missing"))

    def test_cancel_before_process_registration_terminates_late_process(self) -> None:
        process = FakeProcess()
        cli = CodexCLI()
        cli.register_session("future")

        self.assertTrue(cli.cancel_session("future"))
        cli._register_process("future", process)

        self.assertTrue(process.terminated)

    def test_bridge_cancel_before_runtime_session_binding_is_transferred(self) -> None:
        class RecordingCodex:
            def __init__(self):
                self.known = []
                self.cancelled = []

            def register_session(self, session_id):
                self.known.append(session_id)

            def cancel_session(self, session_id):
                if session_id not in self.known:
                    return False
                self.cancelled.append(session_id)
                return True

        with tempfile.TemporaryDirectory() as raw_tmp:
            codex = RecordingCodex()
            runtime = CodexSkillRuntime(project_root=Path(raw_tmp), codex=codex, dry_run=True)

            self.assertTrue(runtime.cancel_session("bridge-early"))
            session = runtime._new_session("probe")
            runtime._bind_bridge_session("bridge-early", session.id)

        self.assertEqual([session.id], codex.cancelled)


if __name__ == "__main__":
    unittest.main()
