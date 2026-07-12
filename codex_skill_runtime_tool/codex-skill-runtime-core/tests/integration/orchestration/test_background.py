from __future__ import annotations

import sys
import tempfile
import time
import unittest
import concurrent.futures
import warnings
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.orchestration.automations import AutomationService
from runtime.orchestration.channels import ChannelService, PairingError
from runtime.orchestration.monitors import MonitorService
from runtime.state.database import StateDatabase


class BackgroundTests(unittest.TestCase):
    def test_real_monitor_persists_each_line_and_stops(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            service = MonitorService(database)
            monitor = service.start("lines", [sys.executable, "-u", "-c",
                "import time; print('one',flush=True); print('two',flush=True); time.sleep(30)"], timeout_seconds=60)
            deadline = time.time() + 5
            while len(service.events(monitor.id)) < 2 and time.time() < deadline:
                time.sleep(0.02)
            service.stop(monitor.id, reason="test")
            events = service.events(monitor.id)
            current = service.get(monitor.id)

        self.assertEqual(["one", "two"], [item["line"] for item in events[:2]])
        self.assertEqual("STOPPED", current.status)

    def test_monitor_timeout_closes_once_and_restart_preserves_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ResourceWarning)
                service = MonitorService(StateDatabase(root))
                monitor = service.start(
                    "timeout", [sys.executable, "-u", "-c",
                                "import time; print('ready',flush=True); time.sleep(30)"],
                    timeout_seconds=0.1,
                )
                deadline = time.monotonic() + 3
                while service.get(monitor.id).status == "RUNNING" and time.monotonic() < deadline:
                    time.sleep(0.02)
                timed_out = service.get(monitor.id)
                restarted = MonitorService(StateDatabase(root))
                after_restart = restarted.get(monitor.id)

        self.assertEqual("STOPPED", timed_out.status)
        self.assertEqual("timeout", timed_out.reason)
        self.assertEqual(timed_out, after_restart)
        self.assertEqual((), tuple(item for item in caught if item.category is ResourceWarning))

    def test_channel_pairing_dedup_offset_ack_and_replay(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = ChannelService(StateDatabase(Path(raw_tmp)))
            channel = service.create("webhook", identity={"tenant": "t1"}, pairing={"senders": ["alice"]})
            with self.assertRaises(PairingError):
                service.ingest(channel.id, event_id="bad", sender="mallory", payload={})
            first = service.ingest(channel.id, event_id="e1", sender="alice", payload={"text": "hello"})
            duplicate = service.ingest(channel.id, event_id="e1", sender="alice", payload={"text": "changed"})
            second = service.ingest(channel.id, event_id="e2", sender="alice", payload={"text": "next"})
            service.ack(channel.id, first.event_id)
            replay = service.replay(channel.id, after_offset=0)

        self.assertEqual(first.id, duplicate.id)
        self.assertEqual((1, 2), tuple(item.offset for item in replay))
        self.assertTrue(replay[0].acked)
        self.assertEqual("next", second.payload["text"])

    def test_automation_due_and_forbid_overlap_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = AutomationService(StateDatabase(Path(raw_tmp)))
            automation = service.create("heartbeat", trigger={"type": "interval", "seconds": 60},
                                        next_run_at=100.0, timezone="UTC", missed_run_policy="run_once",
                                        concurrency_policy="forbid", workflow_ref="health")
            self.assertEqual((), service.due(now=99.0))
            due = service.due(now=100.0)
            run = service.claim(due[0].id, now=100.0)
            self.assertEqual((), service.due(now=160.0))
            service.complete(run.id, now=161.0)
            self.assertEqual((automation.id,), tuple(item.id for item in service.due(now=161.0)))

    def test_restart_reconciles_unrecoverable_monitor_and_automation_run(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            now = "2026-01-01T00:00:00+00:00"
            with database.transaction(write=True) as connection:
                connection.execute(
                    "INSERT INTO monitors_v4 VALUES(?,?,?,?,?,?,?,?,?)",
                    ("lost", "lost", "[]", 99999999, "RUNNING", None, None, now, now),
                )
            monitor_service = MonitorService(StateDatabase(Path(raw_tmp)))
            self.assertEqual("LOST", monitor_service.get("lost").status)

            automation_service = AutomationService(database)
            automation = automation_service.create(
                "restart", trigger={"type": "interval", "seconds": 60}, next_run_at=100,
                timezone="UTC", missed_run_policy="run_once", concurrency_policy="forbid",
                workflow_ref="work",
            )
            run = automation_service.claim(automation.id, now=100)
            restarted = AutomationService(StateDatabase(Path(raw_tmp)))
            self.assertIsNone(restarted.get(automation.id).active_run_id)
            self.assertEqual("FAILED", restarted.get_run(run.id).status)

    def test_automation_validates_timezone_and_applies_skip_missed_policy(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = AutomationService(StateDatabase(Path(raw_tmp)))
            with self.assertRaises(ValueError):
                service.create("bad", trigger={"type": "interval", "seconds": 60}, next_run_at=0,
                               timezone="Mars/Olympus", missed_run_policy="skip",
                               concurrency_policy="forbid", workflow_ref="x")
            automation = service.create(
                "skip", trigger={"type": "interval", "seconds": 60}, next_run_at=100,
                timezone="UTC", missed_run_policy="skip", concurrency_policy="forbid", workflow_ref="x",
            )
            self.assertEqual((), service.due(now=281))
            self.assertGreater(service.get(automation.id).next_run_at, 281)

    def test_channel_concurrent_ingest_has_unique_ordered_offsets(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = ChannelService(StateDatabase(Path(raw_tmp)))
            channel = service.create("parallel", identity={"tenant": "t"}, pairing={"senders": ["s"]})

            def ingest(index):
                return service.ingest(channel.id, event_id=f"e-{index % 10}", sender="s",
                                      payload={"index": index})

            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
                list(pool.map(ingest, range(40)))
            replay = service.replay(channel.id)

        self.assertEqual(10, len(replay))
        self.assertEqual(tuple(range(1, 11)), tuple(item.offset for item in replay))


if __name__ == "__main__":
    unittest.main()
