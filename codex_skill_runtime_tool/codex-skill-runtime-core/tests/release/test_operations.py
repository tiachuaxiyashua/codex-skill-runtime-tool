from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.services.doctor import Doctor, DoctorStatus
from runtime.services.release_gate import RequiredSuite, ReleaseGate
from runtime.services.retention import RetentionService
from runtime.services.workspace_dependencies import WorkspaceDependencyResolver
from runtime.state.blobs import BlobStore
from runtime.state.database import StateDatabase
from runtime.state.repository import StateRepository


class OperationsTests(unittest.TestCase):
    def test_retention_dry_run_protects_active_and_deletes_unreferenced_blob(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            repository = StateRepository(database)
            old = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat(timespec="seconds")
            repository.upsert_session("active", label="active", status="running")
            repository.upsert_session("expired", label="expired", status="done")
            blob_store = BlobStore(root, database)
            blob = blob_store.put(b"retention-artifact", media_type="text/plain")
            blob_store.add_reference("artifact-1", "expired", blob.digest, path="report.txt",
                                     media_type="text/plain", provenance={})
            with database.transaction(write=True) as connection:
                connection.execute("UPDATE sessions SET created_at=?,updated_at=? WHERE id='expired'", (old, old))
                connection.execute("UPDATE sessions SET created_at=?,updated_at=? WHERE id='active'", (old, old))

            service = RetentionService(root, database)
            preview = service.apply(older_than_days=30, dry_run=True)
            self.assertEqual(("expired",), preview.session_ids)
            self.assertTrue(blob.path.is_file())
            self.assertIsNotNone(repository.get_session("expired"))

            applied = service.apply(older_than_days=30, dry_run=False)
            self.assertEqual(("expired",), applied.session_ids)
            self.assertFalse(blob.path.exists())
            self.assertIsNone(repository.get_session("expired"))
            self.assertIsNotNone(repository.get_session("active"))

    def test_doctor_reports_stable_pass_warn_fail_and_capacity(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            database.initialize()
            doctor = Doctor(root, database, command_runner=lambda command: (127, "", "missing"))
            report = doctor.run(capacity_warning_bytes=0)

        by_name = {item.name: item for item in report.checks}
        self.assertEqual(DoctorStatus.PASS, by_name["database.integrity"].status)
        self.assertEqual(DoctorStatus.WARN, by_name["host.codex"].status)
        self.assertEqual(DoctorStatus.WARN, by_name["host.claude"].status)
        self.assertEqual(DoctorStatus.WARN, by_name["state.capacity"].status)
        self.assertEqual("WARN", report.status.value)
        self.assertEqual(report.to_json(), json.dumps(json.loads(report.to_json()), sort_keys=True,
                                                       ensure_ascii=True, separators=(",", ":")))

    def test_doctor_reports_workspace_dependency_versions_without_host_loader(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            resolver = WorkspaceDependencyResolver(
                env={"PATH": ""}, version_runner=lambda _: (127, "missing"),
            )
            report = Doctor(root, database, dependency_resolver=resolver).run()

        check = next(item for item in report.checks if item.name == "workspace.dependencies")
        self.assertEqual(DoctorStatus.WARN, check.status)
        self.assertEqual("MISSING", check.data["node"]["status"])
        self.assertEqual("MISSING", check.data["playwright"]["status"])
        self.assertEqual("MISSING", check.data["python"]["status"])

    def test_release_gate_rejects_zero_discovery_and_runs_nonempty_suite(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            empty = root / "empty"
            good = root / "good"
            empty.mkdir()
            good.mkdir()
            (good / "test_ok.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n def test_ok(self): self.assertTrue(True)\n",
                encoding="utf-8",
            )
            gate = ReleaseGate((RequiredSuite("empty", empty), RequiredSuite("good", good)))
            result = gate.run()

        self.assertFalse(result.passed)
        self.assertEqual(0, result.suites[0].discovered)
        self.assertIn("zero tests", result.suites[0].error)
        self.assertEqual(1, result.suites[1].discovered)
        self.assertEqual(0, result.suites[1].failures)


if __name__ == "__main__":
    unittest.main()
