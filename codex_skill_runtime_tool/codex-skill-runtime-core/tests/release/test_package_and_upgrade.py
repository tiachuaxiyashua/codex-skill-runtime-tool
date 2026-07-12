from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
import unittest
import json
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.state.database import StateDatabase
from runtime.state.migrations import MIGRATIONS, SCHEMA_VERSION


class PackageAndUpgradeTests(unittest.TestCase):
    def test_stable_public_api_exposes_approval_and_dynamic_context_types(self) -> None:
        import runtime

        self.assertEqual(
            {"Approval", "ApprovalConflict", "ApprovalService", "DynamicContextError"},
            {
                name
                for name in runtime.__all__
                if name in {"Approval", "ApprovalConflict", "ApprovalService", "DynamicContextError"}
            },
        )
        for name in ("Approval", "ApprovalConflict", "ApprovalService", "DynamicContextError"):
            self.assertTrue(hasattr(runtime, name), name)

    def test_repository_ci_matrix_covers_three_platforms_and_live_gate(self) -> None:
        workflow = CORE_ROOT.parents[1] / ".github/workflows/universal-runtime-release.yml"
        text = workflow.read_text(encoding="utf-8")
        pyproject = (CORE_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("os: [macos-latest, ubuntu-latest, windows-latest]", text)
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("scripts/run_live_provider_qualification.py", text)
        self.assertIn("OPENAI_LIVE_MODEL", text)
        self.assertIn("ANTHROPIC_LIVE_MODEL", text)
        self.assertIn("python -m pip install --find-links ../dist", text)
        self.assertIn("scripts/run_portability_smoke.py", text)
        self.assertIn("portability-${{ runner.os }}-py${{ matrix.python }}", text)
        self.assertIn("release-gate", text)
        self.assertNotIn("--no-build-isolation", text)
        self.assertIn('"wheel"', pyproject)

    def test_v4_upgrade_to_current_and_backup_rollback_preserve_old_data(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / "runtime.db"
            connection = sqlite3.connect(path)
            try:
                connection.execute("BEGIN")
                for version in range(1, 5):
                    for statement in MIGRATIONS[version].split(";"):
                        if statement.strip():
                            connection.execute(statement)
                    connection.execute("INSERT INTO schema_migrations(version,applied_at) VALUES(?,?)",
                                       (version, "now"))
                connection.execute(
                    "INSERT INTO sessions(id,label,status,created_at,updated_at) VALUES(?,?,?,?,?)",
                    ("v4-session", "v4", "done", "now", "now"),
                )
                connection.commit()
            finally:
                connection.close()
            backup = root / "runtime-v4.backup"
            shutil.copy2(path, backup)

            current = StateDatabase(root)
            current.initialize()
            self.assertEqual(SCHEMA_VERSION, current.schema_version())
            self.assertIn("runtime_bridge_sessions_v5", current.tables())
            self.assertIn("runtime_bridge_operations_v6", current.tables())
            self.assertIn("decision_inbox_v9", current.tables())
            self.assertIn("memory_facts_v9", current.tables())
            self.assertIn("traces_v10", current.tables())
            self.assertIn("workflow_cache_v11", current.tables())
            self.assertIn("large_results_v12", current.tables())
            with current.transaction() as connection:
                self.assertEqual("v4-session", connection.execute(
                    "SELECT id FROM sessions WHERE id='v4-session'",
                ).fetchone()[0])

            path.unlink()
            shutil.copy2(backup, path)
            rollback = sqlite3.connect(path)
            try:
                version = rollback.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
                session = rollback.execute("SELECT id FROM sessions WHERE id='v4-session'").fetchone()[0]
                tables = {row[0] for row in rollback.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'",
                )}
            finally:
                rollback.close()
        self.assertEqual(4, version)
        self.assertEqual("v4-session", session)
        self.assertNotIn("runtime_bridge_sessions_v5", tables)


if __name__ == "__main__":
    unittest.main()
