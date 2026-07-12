from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.services.approvals import ApprovalConflict, ApprovalService
from runtime.state.database import StateDatabase


class ApprovalLifecycleTests(unittest.TestCase):
    """HST-09 ask/allow/deny/disconnect/expiry/multi-pending E2E."""

    def test_multiple_approvals_survive_disconnect_and_resolve_allow_deny(self) -> None:
        now = [100.0]
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            service = ApprovalService(StateDatabase(root), clock=lambda: now[0])
            write = service.request(
                "session", operation="write_file", scope={"path": "report.md"},
                prompt="Allow report write?", expires_in=60, idempotency_key="write",
            )
            shell = service.request(
                "session", operation="shell", scope={"command": "make test"},
                prompt="Allow tests?", expires_in=60, idempotency_key="shell",
            )

            reconnected = ApprovalService(StateDatabase(root), clock=lambda: now[0])
            pending = reconnected.pending("session")
            allowed = reconnected.decide(write.id, decision="allow", actor="user")
            denied = reconnected.decide(shell.id, decision="deny", actor="user")
            with self.assertRaises(ApprovalConflict):
                reconnected.decide(write.id, decision="deny", actor="other")

        self.assertEqual((write.id, shell.id), tuple(item.id for item in pending))
        self.assertEqual("ALLOW", allowed.status)
        self.assertEqual({"path": "report.md"}, allowed.scope)
        self.assertEqual("DENY", denied.status)

    def test_expiry_is_terminal_and_idempotent_request_does_not_duplicate(self) -> None:
        now = [200.0]
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = ApprovalService(StateDatabase(Path(raw_tmp)), clock=lambda: now[0])
            first = service.request(
                "session", operation="network", scope={"host": "example.test"},
                prompt="Allow network?", expires_in=5, idempotency_key="network",
            )
            now[0] = 201.0
            duplicate = service.request(
                "session", operation="network", scope={"host": "example.test"},
                prompt="Allow network?", expires_in=5, idempotency_key="network",
            )
            now[0] = 206.0
            expired = service.get(first.id)
            pending = service.pending("session")
            with self.assertRaises(ApprovalConflict):
                service.decide(first.id, decision="allow", actor="user")

        self.assertEqual(first.id, duplicate.id)
        self.assertEqual("EXPIRED", expired.status)
        self.assertEqual((), pending)


if __name__ == "__main__":
    unittest.main()
