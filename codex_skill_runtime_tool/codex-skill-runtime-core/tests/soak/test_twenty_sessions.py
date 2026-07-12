from __future__ import annotations

import concurrent.futures
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.state.blobs import BlobStore
from runtime.state.database import StateDatabase
from runtime.state.leases import LeaseManager
from runtime.state.repository import StateRepository


class TwentySessionSoakTests(unittest.TestCase):
    def test_fixed_twenty_session_workload_with_worker_recovery(self) -> None:
        duration = float(os.environ.get("RUNTIME_SOAK_SECONDS", "3"))
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            repository = StateRepository(database)
            blobs = BlobStore(root, database)
            session_ids = [f"session-{index:02d}" for index in range(20)]
            for session_id in session_ids:
                repository.upsert_session(session_id, label=session_id, status="running")

            started = time.monotonic()
            deadline = started + duration

            def work(index: int) -> int:
                session_id = session_ids[index]
                iteration = 0
                while time.monotonic() < deadline or iteration == 0:
                    key = f"{index}-{iteration}"
                    if index < 5:
                        repository.append_event(session_id, "conversation.turn", key, {"session": session_id}, idempotency_key=key)
                    elif index < 10:
                        blob = blobs.put(f"{session_id}:{iteration}".encode())
                        repository.upsert_job({"id": key, "operation": "tool", "status": "done", "command": [],
                                               "cwd": str(root), "metadata": {"session": session_id, "blob": blob.digest}})
                    elif index < 14:
                        repository.append_event(session_id, "mcp.message", key, {"session": session_id}, idempotency_key=key)
                    elif index < 17:
                        repository.upsert_workflow(f"workflow-{session_id}", session_id, "running", {"iteration": iteration})
                    else:
                        repository.upsert_session(session_id, label=session_id, status="waiting_user" if iteration % 2 else "running")
                    iteration += 1
                    time.sleep(0.02)
                repository.upsert_session(session_id, label=session_id, status="cancelled" if index >= 17 else "done")
                return iteration

            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
                future = [pool.submit(work, index) for index in range(20)]
                rtos = []
                next_kill = started
                kill_index = 0
                while time.monotonic() < deadline:
                    if time.monotonic() >= next_kill:
                        rtos.append(self._kill_and_recover_worker(root, f"soak-worker-{kill_index}"))
                        kill_index += 1
                        next_kill += 600
                    time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
                counts = [item.result() for item in future]

            self.assertTrue(all(count > 0 for count in counts))
            self.assertTrue(rtos)
            self.assertLessEqual(max(rtos), 60.0)
            for index, session_id in enumerate(session_ids):
                session = repository.get_session(session_id)
                self.assertEqual("cancelled" if index >= 17 else "done", session["status"])
                for event in repository.list_events(session_id):
                    self.assertEqual(session_id, event["payload"]["session"])
            self.assertEqual("ok", database.integrity_check())
            self.assertEqual([], database.foreign_key_violations())

    def _kill_and_recover_worker(self, root: Path, resource: str) -> float:
        ready = root / f"{resource}.ready"
        code = (
            "import sys,time; from pathlib import Path; "
            f"sys.path.insert(0,{str(CORE_ROOT)!r}); "
            "from runtime.state.database import StateDatabase; from runtime.state.leases import LeaseManager; "
            f"root=Path({str(root)!r}); LeaseManager(StateDatabase(root)).claim({resource!r},'old',ttl_seconds=.4); "
            f"Path({str(ready)!r}).write_text('ready'); time.sleep(60)"
        )
        process = subprocess.Popen([sys.executable, "-c", code])
        limit = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < limit:
            time.sleep(0.02)
        self.assertTrue(ready.exists(), "worker did not acquire lease")
        process.terminate()
        process.wait(timeout=5)
        began = time.monotonic()
        time.sleep(0.45)
        lease = LeaseManager(StateDatabase(root)).claim(resource, "replacement", ttl_seconds=5)
        self.assertGreaterEqual(lease.fencing_token, 2)
        return time.monotonic() - began


if __name__ == "__main__":
    unittest.main()
