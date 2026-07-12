from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.state.blobs import BlobStore
from runtime.state.database import StateDatabase
from runtime.state.replay import StateReplayer
from runtime.state.repository import StateRepository


class StateReplayTests(unittest.TestCase):
    def test_replay_rebuilds_same_observable_hash_without_external_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            repository = StateRepository(database)
            repository.upsert_session(
                "source", label="source", status="done", metadata={"component": "hybrid"},
                outcome={"status": "SUCCESS", "message": "done"},
            )
            repository.append_event(
                "source", "tool.finish", "Read fixture", {"tool": "read_file", "status": "OK"},
                idempotency_key="read-1",
            )
            blob = BlobStore(root, database).put(b"artifact-content", media_type="text/plain")
            BlobStore(root, database).add_reference(
                "artifact-source", "source", blob.digest, path="reports/result.txt",
                media_type="text/plain", provenance={"tool": "read_file"},
            )
            replayer = StateReplayer(database)

            source = replayer.snapshot("source")
            target = replayer.replay(source, target_session_id="target")

        self.assertEqual(source.state_hash, target.state_hash)
        self.assertEqual("target", target.session_id)
        self.assertEqual(1, len(target.events))
        self.assertEqual(1, len(target.artifacts))
        self.assertEqual("reports/result.txt", target.artifacts[0]["path"])
        self.assertEqual("runtime-event/v1", source.events[0]["schema_version"])
        self.assertEqual(source.events[0]["schema_version"], target.events[0]["schema_version"])

    def test_idempotent_event_retry_does_not_change_replay_hash(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            repository = StateRepository(database)
            repository.upsert_session("session", label="session", status="running")
            repository.append_event("session", "progress", "one", {"value": 1}, idempotency_key="same")
            before = StateReplayer(database).snapshot("session")

            repository.append_event("session", "progress", "changed", {"value": 2}, idempotency_key="same")
            after = StateReplayer(database).snapshot("session")

        self.assertEqual(before.state_hash, after.state_hash)
        self.assertEqual(before.events, after.events)

    def test_replay_preserves_path_only_artifact_without_inventing_blob(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            repository = StateRepository(database)
            repository.upsert_session("source", label="source", status="done")
            with database.transaction(write=True) as connection:
                connection.execute(
                    "INSERT INTO artifacts VALUES(?,?,?,?,?,?,?)",
                    ("path-only", "source", None, "external/report.txt", "text/plain", "{}", "now"),
                )
            replayer = StateReplayer(database)

            target = replayer.replay(replayer.snapshot("source"), target_session_id="target")

        self.assertEqual("", target.artifacts[0]["blob_digest"])
        self.assertEqual("external/report.txt", target.artifacts[0]["path"])

    def test_failed_replay_removes_partial_target_and_restores_blob_references(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            repository = StateRepository(database)
            repository.upsert_session("source", label="source", status="done")
            blob_store = BlobStore(root, database)
            blob = blob_store.put(b"artifact")
            blob_store.add_reference("source-artifact", "source", blob.digest, path="artifact.txt")
            snapshot = StateReplayer(database).snapshot("source")
            blob.path.unlink()

            with self.assertRaises(Exception):
                StateReplayer(database).replay(snapshot, target_session_id="target")

            with database.transaction() as connection:
                target = connection.execute("SELECT 1 FROM sessions WHERE id='target'").fetchone()
                ref_count = connection.execute(
                    "SELECT ref_count FROM blobs WHERE digest=?", (blob.digest,),
                ).fetchone()[0]

        self.assertIsNone(target)
        self.assertEqual(1, ref_count)


if __name__ == "__main__":
    unittest.main()
