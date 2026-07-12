from __future__ import annotations

import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.state.database import StateDatabase
from runtime.state.migrations import SCHEMA_VERSION, REQUIRED_TABLES
from runtime.state.repository import StateRepository
from runtime.state.legacy import LegacyStateMigrator, LegacyImportError


class StateMigrationTests(unittest.TestCase):
    def test_wal_mode_retries_transient_initialization_lock(self) -> None:
        class LockedOnceConnection:
            def __init__(self):
                self.row_factory = None
                self.journal_attempts = 0

            def execute(self, statement):
                if statement == "PRAGMA journal_mode=WAL":
                    self.journal_attempts += 1
                    if self.journal_attempts == 1:
                        raise __import__("sqlite3").OperationalError("database is locked")
                return self

        connection = LockedOnceConnection()
        with tempfile.TemporaryDirectory() as raw_tmp, patch(
            "runtime.state.database.sqlite3.connect", return_value=connection,
        ):
            result = StateDatabase(Path(raw_tmp), timeout_seconds=0.2).connect()

        self.assertIs(connection, result)
        self.assertEqual(2, connection.journal_attempts)

    def test_initialized_read_does_not_reacquire_migration_write_lock(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp), timeout_seconds=0.1)
            database.initialize()
            writer = database.connect()
            writer.execute("BEGIN IMMEDIATE")
            try:
                with database.transaction() as reader:
                    self.assertEqual(1, reader.execute("SELECT 1").fetchone()[0])
            finally:
                writer.rollback()
                writer.close()

    def test_failed_migration_rolls_back_schema_and_version_together(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            with patch("runtime.state.database.MIGRATION_1", "CREATE TABLE partial(id INTEGER); INVALID SQL;"):
                with self.assertRaises(Exception):
                    database.initialize()
            with database.connect() as connection:
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("partial", tables)
            self.assertNotIn("schema_migrations", tables)

    def test_empty_database_initializes_wal_schema_and_reopens_idempotently(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            database.initialize()
            database.initialize()

            self.assertEqual(SCHEMA_VERSION, database.schema_version())
            self.assertEqual("wal", database.pragma("journal_mode").lower())
            self.assertTrue(REQUIRED_TABLES.issubset(database.tables()))
            self.assertEqual("ok", database.integrity_check())
            self.assertEqual([], database.foreign_key_violations())

    def test_legacy_jobs_import_is_backed_up_idempotent_and_exportable(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            legacy = root / "jobs" / "jobs.json"
            legacy.parent.mkdir(parents=True)
            jobs = [{"id": "job-1", "operation": "probe", "status": "done", "command": ["true"], "cwd": "."}]
            legacy.write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
            repository = StateRepository(StateDatabase(root))
            migrator = LegacyStateMigrator(root, repository)

            first = migrator.import_jobs(legacy)
            second = migrator.import_jobs(legacy)
            export = migrator.export_jobs(root / "rollback" / "jobs.json")

            self.assertFalse(first.already_imported)
            self.assertTrue(second.already_imported)
            self.assertEqual(1, first.imported_count)
            self.assertEqual(1, len(repository.list_jobs()))
            self.assertTrue(first.backup_path.is_file())
            manifest = json.loads((first.backup_path.parent / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(str(legacy.resolve()), manifest["source_path"])
            self.assertEqual(first.content_hash, manifest["sha256"])
            self.assertEqual(str(first.backup_path), manifest["backup_path"])
            self.assertEqual(jobs[0]["id"], json.loads(export.read_text())["jobs"][0]["id"])

    def test_malformed_legacy_json_is_backed_up_but_not_marked_imported(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            legacy = root / "jobs" / "jobs.json"
            legacy.parent.mkdir(parents=True)
            legacy.write_text('{"jobs": [', encoding="utf-8")
            repository = StateRepository(StateDatabase(root))
            migrator = LegacyStateMigrator(root, repository)

            with self.assertRaises(LegacyImportError) as raised:
                migrator.import_jobs(legacy)

            self.assertTrue(raised.exception.backup_path.is_file())
            self.assertEqual([], repository.list_imports())

    def test_legacy_session_directory_imports_idempotently_and_exports_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            session_dir = root / "legacy-sessions" / "session-1"
            session_dir.mkdir(parents=True)
            (session_dir / "session-state.json").write_text(
                json.dumps({"session_id": "session-1", "label": "legacy", "status": "done", "metadata": {"source": "legacy"}}),
                encoding="utf-8",
            )
            events = [
                {"type": "start", "message": "started", "data": {"n": 1}},
                {"type": "stop", "message": "stopped", "data": {"n": 2}},
            ]
            (session_dir / "events.jsonl").write_text("\n".join(json.dumps(item) for item in events), encoding="utf-8")
            (session_dir / "transcript.jsonl").write_text("transcript", encoding="utf-8")
            repository = StateRepository(StateDatabase(root / "state"))
            migrator = LegacyStateMigrator(root / "state", repository)

            first = migrator.import_sessions(session_dir.parent)
            second = migrator.import_sessions(session_dir.parent)
            exported = migrator.export_sessions(root / "rollback-sessions")

            self.assertEqual(1, first.imported_count)
            self.assertTrue(second.already_imported)
            self.assertTrue((first.backup_path / "session-1" / "session-state.json").is_file())
            self.assertEqual(2, len(repository.list_events("session-1")))
            self.assertTrue((exported / "session-1" / "session-state.json").is_file())
            self.assertTrue((exported / "session-1" / "events.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()
