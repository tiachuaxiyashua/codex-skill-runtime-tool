from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.reference_tools import create_worktree, exit_worktree


class WorkspaceIsolationTests(unittest.TestCase):
    def test_two_agent_worktrees_surface_same_file_merge_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp) / "repo"
            state = Path(raw_tmp) / "state"
            session = Path(raw_tmp) / "session"
            root.mkdir(); state.mkdir(); session.mkdir()
            self._git(root, "init")
            self._git(root, "config", "user.email", "runtime@example.test")
            self._git(root, "config", "user.name", "Runtime Test")
            (root / "shared.txt").write_text("base\n", encoding="utf-8")
            self._git(root, "add", "shared.txt")
            self._git(root, "commit", "-m", "base")

            first = create_worktree(root, session, name="agent-a", branch="agent-a", base="HEAD")
            second = create_worktree(root, session, name="agent-b", branch="agent-b", base="HEAD")
            first_root, second_root = Path(first["path"]), Path(second["path"])
            (first_root / "shared.txt").write_text("agent-a\n", encoding="utf-8")
            (second_root / "shared.txt").write_text("agent-b\n", encoding="utf-8")
            self._git(first_root, "add", "shared.txt"); self._git(first_root, "commit", "-m", "agent a")
            self._git(second_root, "add", "shared.txt"); self._git(second_root, "commit", "-m", "agent b")

            self._git(root, "merge", "agent-a")
            conflict = subprocess.run(
                ["git", "merge", "agent-b"], cwd=root, text=True, capture_output=True,
            )

            self.assertNotEqual(0, conflict.returncode)
            self.assertIn("CONFLICT", conflict.stdout + conflict.stderr)
            self.assertIn("<<<<<<<", (root / "shared.txt").read_text(encoding="utf-8"))
            self._git(root, "merge", "--abort")
            self.assertEqual("agent-a\n", (root / "shared.txt").read_text(encoding="utf-8"))
            self.assertEqual("agent-b\n", (second_root / "shared.txt").read_text(encoding="utf-8"))
            exit_worktree(root, session, path=str(first_root), remove=True)
            exit_worktree(root, session, path=str(second_root), remove=True)

    @staticmethod
    def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=root, text=True, capture_output=True, check=True,
        )


if __name__ == "__main__":
    unittest.main()
