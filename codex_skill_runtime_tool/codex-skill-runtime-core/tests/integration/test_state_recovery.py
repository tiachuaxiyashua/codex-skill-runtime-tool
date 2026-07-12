from __future__ import annotations

import concurrent.futures
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.state.blobs import BlobIntegrityError, BlobStore
from runtime.state.database import StateDatabase
from runtime.state.leases import LeaseConflict, LeaseManager
from runtime.state.repository import StateRepository
from runtime.state.job_claims import JobLeaseCoordinator
from runtime.jobs import JobRegistry
from runtime.session import RuntimeSession


class MutableClock:
    def __init__(self, value: float = 1000.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class StateRecoveryTests(unittest.TestCase):
    def test_large_outputs_and_terminal_logs_are_content_addressed(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            with patch.dict(os.environ, {"SKILL_RUNTIME_STATE_ROOT": str(root / "state")}):
                session = RuntimeSession(root, "large-output")
                session.event("probe", "event")
                session.write_text("large.txt", "x" * 70000)
                session.write_json("large.json", {"content": "y" * 70000})
                session.set_status("done")
            database = StateDatabase(root / "state")
            with database.transaction() as connection:
                paths = {row[0] for row in connection.execute("SELECT path FROM artifacts WHERE session_id=?", (session.id,))}
                blob_count = connection.execute("SELECT COUNT(*) FROM blobs WHERE ref_count>0").fetchone()[0]
            self.assertTrue(any(path.endswith("large.txt") for path in paths))
            self.assertTrue(any(path.endswith("large.json") for path in paths))
            self.assertTrue(any(path.endswith("events.jsonl") for path in paths))
            self.assertTrue(any(path.endswith("transcript.jsonl") for path in paths))
            self.assertGreaterEqual(blob_count, 4)

    def test_job_claim_update_and_expiry_recovery_are_fenced(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            repository = StateRepository(StateDatabase(root))
            repository.upsert_job({"id": "job-safe", "operation": "safe", "status": "queued", "command": [], "cwd": str(root)})
            repository.upsert_job({"id": "job-unsafe", "operation": "unsafe", "status": "queued", "command": [], "cwd": str(root)})
            clock = MutableClock()
            coordinator = JobLeaseCoordinator(repository, clock=clock)
            safe = coordinator.claim("job-safe", "worker-a", ttl_seconds=5)
            unsafe = coordinator.claim("job-unsafe", "worker-a", ttl_seconds=5)
            coordinator.update("job-safe", "worker-a", safe.fencing_token, status="running", metadata={"progress": 1})
            clock.value += 6

            recovered = coordinator.recover_expired(retryable_operations={"safe"})

            self.assertEqual({"job-safe", "job-unsafe"}, set(recovered))
            self.assertEqual("queued", repository.get_job("job-safe")["status"])
            self.assertEqual("failed", repository.get_job("job-unsafe")["status"])
            with self.assertRaises(LeaseConflict):
                coordinator.update("job-safe", "worker-a", safe.fencing_token, status="done")
            replacement = coordinator.claim("job-safe", "worker-b", ttl_seconds=5)
            self.assertGreater(replacement.fencing_token, safe.fencing_token)

    def test_runtime_session_persists_authoritative_events_and_legacy_projection(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            with patch.dict(os.environ, {"SKILL_RUNTIME_STATE_ROOT": str(root / "state")}):
                session = RuntimeSession(root, "dual-write")
                session.event("probe", "first", idempotency_key="stable-event", value=1)
                session.event("probe", "retry", idempotency_key="stable-event", value=2)
                artifact = root / "artifact.txt"
                artifact.write_text("artifact-content", encoding="utf-8")
                session.add_artifact(artifact, created_by_agent="probe")
                session.add_artifact(artifact, created_by_agent="probe")
                artifact.write_text("artifact-content-v2", encoding="utf-8")
                session.add_artifact(artifact, created_by_agent="probe")
                session.set_status("done")

            repository = StateRepository(StateDatabase(session.dir.parents[1]))
            events = repository.list_events(session.id)
            self.assertEqual(1, len(events))
            self.assertEqual("first", events[0]["message"])
            self.assertEqual(2, len(session.events_path.read_text(encoding="utf-8").splitlines()))
            with repository.database.transaction() as connection:
                row = connection.execute("SELECT status FROM sessions WHERE id=?", (session.id,)).fetchone()
                artifact_rows = list(connection.execute("SELECT path FROM artifacts WHERE session_id=?", (session.id,)))
                artifact_paths = {item[0] for item in artifact_rows}
                blob_count = connection.execute("SELECT COUNT(*) FROM blobs WHERE ref_count=1").fetchone()[0]
            self.assertEqual("done", row["status"])
            self.assertEqual(4, len(artifact_rows))
            self.assertEqual(3, len(artifact_paths))
            self.assertTrue(any(path.endswith("artifact.txt") for path in artifact_paths))
            self.assertTrue(any(path.endswith("events.jsonl") for path in artifact_paths))
            self.assertTrue(any(path.endswith("transcript.jsonl") for path in artifact_paths))
            self.assertEqual(4, blob_count)

    def test_twenty_sessions_append_ordered_idempotent_events_concurrently(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            repository = StateRepository(StateDatabase(Path(raw_tmp)))
            session_ids = [f"session-{index}" for index in range(20)]
            for session_id in session_ids:
                repository.upsert_session(session_id, label=session_id, status="running")

            def write(session_id):
                for index in range(50):
                    repository.append_event(
                        session_id, "probe", f"event {index}", {"session": session_id, "index": index},
                        idempotency_key=f"event-{index}",
                    )
                repository.append_event(session_id, "probe", "duplicate", {}, idempotency_key="event-0")

            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
                list(pool.map(write, session_ids))

            for session_id in session_ids:
                events = repository.list_events(session_id)
                self.assertEqual(50, len(events))
                self.assertEqual(list(range(1, 51)), [item["sequence"] for item in events])
                self.assertTrue(all(item["payload"]["session"] == session_id for item in events))

    def test_job_registry_has_no_lost_updates_under_forty_threads(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            registry = JobRegistry(root)
            def create(index):
                record = registry.create(
                    operation=f"op-{index}", command=["true"], cwd=root,
                    stdout=root / f"{index}.out", stderr=root / f"{index}.err",
                )
                registry.update(record.id, status="done", returncode=0)
                return record.id
            with concurrent.futures.ThreadPoolExecutor(max_workers=40) as pool:
                ids = list(pool.map(create, range(40)))

            self.assertEqual(40, len(set(ids)))
            self.assertEqual(40, len(registry.list(limit=100)))
            self.assertTrue(all(registry.get(job_id)["status"] == "done" for job_id in ids))
            self.assertEqual("ok", StateDatabase(root).integrity_check())

    def test_expired_lease_reclaim_fences_old_owner(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            clock = MutableClock()
            leases = LeaseManager(database, clock=clock)
            first = leases.claim("job:1", "worker-a", ttl_seconds=10)
            clock.value += 11
            second = leases.claim("job:1", "worker-b", ttl_seconds=10)

            self.assertGreater(second.fencing_token, first.fencing_token)
            with self.assertRaises(LeaseConflict):
                leases.heartbeat("job:1", "worker-a", first.fencing_token, ttl_seconds=10)
            with self.assertRaises(LeaseConflict):
                leases.release("job:1", "worker-a", first.fencing_token)
            self.assertEqual("worker-b", leases.get("job:1").owner)

    def test_expired_owner_cannot_revive_lease_with_late_heartbeat(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            clock = MutableClock()
            leases = LeaseManager(StateDatabase(Path(raw_tmp)), clock=clock)
            lease = leases.claim("job:late", "worker-a", ttl_seconds=5)
            clock.value += 6

            with self.assertRaises(LeaseConflict):
                leases.heartbeat("job:late", "worker-a", lease.fencing_token, ttl_seconds=5)

    def test_concurrent_claim_has_one_winner(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            leases = LeaseManager(database)
            def claim(owner):
                try:
                    return leases.claim("shared", owner, ttl_seconds=30).owner
                except LeaseConflict:
                    return None
            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
                results = list(pool.map(claim, [f"worker-{i}" for i in range(20)]))
            self.assertEqual(1, len([item for item in results if item]))

    def test_concurrent_blob_put_deduplicates_and_detects_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            store = BlobStore(root, StateDatabase(root))
            content = b"same-content" * 1000
            with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
                records = list(pool.map(lambda _: store.put(content, media_type="application/octet-stream"), range(24)))
            self.assertEqual(1, len({record.digest for record in records}))
            self.assertEqual(content, store.get(records[0].digest))
            records[0].path.write_bytes(b"corrupt")
            with self.assertRaises(BlobIntegrityError):
                store.get(records[0].digest)

    def test_blob_artifact_references_are_idempotent_and_counted(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            repository = StateRepository(database)
            repository.upsert_session("session-artifact", label="artifact", status="running")
            store = BlobStore(root, database)
            blob = store.put(b"artifact")

            store.add_reference("artifact-1", "session-artifact", blob.digest, provenance={"tool": "write"})
            store.add_reference("artifact-1", "session-artifact", blob.digest, provenance={"tool": "write"})
            store.add_reference("artifact-2", "session-artifact", blob.digest, provenance={"tool": "copy"})

            with database.transaction() as connection:
                count = connection.execute("SELECT ref_count FROM blobs WHERE digest=?", (blob.digest,)).fetchone()[0]
                artifacts = connection.execute("SELECT COUNT(*) FROM artifacts WHERE blob_digest=?", (blob.digest,)).fetchone()[0]
            self.assertEqual(2, count)
            self.assertEqual(2, artifacts)


if __name__ == "__main__":
    unittest.main()
