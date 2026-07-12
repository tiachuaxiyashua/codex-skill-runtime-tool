from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runtime.task_list import create_task, get_task, update_task


class TaskDagTests(unittest.TestCase):
    def test_unresolved_dependency_blocks_completion(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            blocker = create_task(root, subject="build", description="")
            task = create_task(root, subject="release", description="")
            linked = update_task(root, task_id=task["id"], add_blocked_by=[blocker["id"]])
            completed = update_task(root, task_id=task["id"], status="completed")

        self.assertTrue(linked["success"])
        self.assertFalse(completed["success"])
        self.assertIn("blocked", completed["error"].lower())

    def test_cycle_is_rejected_without_mutating_graph(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            first = create_task(root, subject="first", description="")
            second = create_task(root, subject="second", description="")
            update_task(root, task_id=second["id"], add_blocked_by=[first["id"]])
            cycle = update_task(root, task_id=first["id"], add_blocked_by=[second["id"]])
            current = get_task(root, first["id"])

        self.assertFalse(cycle["success"])
        self.assertIn("cycle", cycle["error"].lower())
        self.assertEqual([], current["blockedBy"])


if __name__ == "__main__":
    unittest.main()
