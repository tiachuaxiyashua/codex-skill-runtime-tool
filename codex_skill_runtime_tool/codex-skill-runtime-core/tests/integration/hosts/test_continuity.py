from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.hosts.base import HostCapabilities, HostSession, HostTurnRequest, HostTurnResult
from runtime.services.conversations import ConversationConflict, ConversationService, SessionSnapshot
from runtime.state.database import StateDatabase
from runtime.state.migrations import SCHEMA_VERSION
from runtime.state.migrations import MIGRATION_1


class ContinuityHost:
    def __init__(self):
        self.requests = []
        self.resumes = []
        self.forks = []
        self.forks_at = []
        self.steers = []
        self.interrupts = []
        self.values = frozenset({"start", "resume", "turn", "plan", "review"})

    def capabilities(self):
        return HostCapabilities("continuity", "1", self.values)

    def start(self, configuration):
        return HostSession("continuity", "native-root", configuration.get("model"), "fake",
                           configuration=dict(configuration))

    def resume(self, session):
        self.resumes.append(session.native_session_id)
        return session

    def fork(self, session):
        self.forks.append(session.native_session_id)
        return replace(session, native_session_id=f"native-child-{len(self.forks)}",
                       parent_native_session_id=session.native_session_id)

    def fork_at(self, session, *, through_sequence, total_turns):
        self.forks_at.append((session.native_session_id, through_sequence, total_turns))
        return replace(session, native_session_id=f"native-child-at-{through_sequence}",
                       parent_native_session_id=session.native_session_id)

    def turn(self, session, request):
        self.requests.append((session.native_session_id, request.text))
        number = len(self.requests)
        return HostTurnResult(replace(session, native_response_id=f"response-{number}"),
                              f"turn-{number}", "SUCCESS", f"answer-{request.text}",
                              {"input_tokens": len(request.text), "output_tokens": 1},
                              request_bytes=len(request.text.encode("utf-8")))

    def steer(self, session, turn_id, text):
        self.steers.append((session.native_session_id, turn_id, text))
        return HostTurnResult(session, turn_id, "running")

    def interrupt(self, session, turn_id):
        self.interrupts.append((session.native_session_id, turn_id))


class ConversationContinuityTests(unittest.TestCase):
    def test_schema_v2_is_transactional_and_reopens(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            database.initialize()
            self.assertEqual(SCHEMA_VERSION, database.schema_version())
            self.assertTrue({"conversation_bindings", "conversation_turns"}.issubset(database.tables()))
            StateDatabase(Path(raw_tmp)).initialize()
            self.assertEqual("ok", database.integrity_check())

    def test_existing_v1_database_upgrades_in_place(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            with database.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                for statement in MIGRATION_1.split(";"):
                    if statement.strip():
                        connection.execute(statement)
                connection.execute("INSERT INTO schema_migrations(version,applied_at) VALUES(1,'now')")
                connection.execute("INSERT INTO sessions(id,label,status,created_at,updated_at) VALUES('old','old','done','now','now')")
                connection.commit()

            database.initialize()

            self.assertEqual(SCHEMA_VERSION, database.schema_version())
            self.assertTrue({"conversation_bindings", "conversation_turns"}.issubset(database.tables()))
            with database.transaction() as connection:
                self.assertEqual("old", connection.execute("SELECT id FROM sessions WHERE id='old'").fetchone()[0])

    def test_ten_turns_resume_after_restart_without_full_history_resend(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            host = ContinuityHost()
            service = ConversationService(StateDatabase(root), {"continuity": host})
            snapshot = SessionSnapshot("continuity", "fake", "model", "component-hash", ("read",),
                                       "normal", "never")
            conversation = service.start(snapshot)
            prompts = [f"turn-{index}-" + "x" * 20 for index in range(10)]
            for prompt in prompts:
                service.turn(conversation.id, prompt)

            restarted = ConversationService(StateDatabase(root), {"continuity": host})
            resumed = restarted.resume(conversation.id)
            restarted.turn(conversation.id, "after-restart")
            metrics = restarted.metrics(conversation.id)

        self.assertEqual([item for item in prompts] + ["after-restart"], [item[1] for item in host.requests])
        self.assertEqual(["native-root"], host.resumes)
        self.assertEqual("component-hash", resumed.snapshot.component_hash)
        self.assertLessEqual(metrics.repeated_input_bytes, metrics.full_history_baseline_bytes * 0.5)
        self.assertEqual(11, metrics.turn_count)

    def test_fork_inherits_prior_turns_but_isolates_new_turns(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            host = ContinuityHost()
            service = ConversationService(StateDatabase(Path(raw_tmp)), {"continuity": host})
            parent = service.start(SessionSnapshot("continuity", "fake", "model", "hash", (), "normal", "never"))
            service.turn(parent.id, "shared-1")
            service.turn(parent.id, "shared-2")
            child = service.fork(parent.id, through_sequence=1)
            service.turn(parent.id, "parent-only")
            service.turn(child.id, "child-only")

            parent_text = [item.input_text for item in service.list_turns(parent.id)]
            child_text = [item.input_text for item in service.list_turns(child.id)]

        self.assertEqual(["shared-1", "shared-2", "parent-only"], parent_text)
        self.assertEqual(["shared-1", "child-only"], child_text)
        self.assertNotEqual(parent.native_session_id, child.native_session_id)
        self.assertEqual([("native-root", 1, 2)], host.forks_at)

    def test_stale_steer_is_rejected_and_cancel_is_terminal_once(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            host = ContinuityHost()
            service = ConversationService(StateDatabase(Path(raw_tmp)), {"continuity": host})
            conversation = service.start(SessionSnapshot("continuity", "fake", "model", "hash", (), "normal", "never"))
            service.set_active_turn(conversation.id, "active-1")
            with self.assertRaises(ConversationConflict):
                service.steer(conversation.id, "stale", "direction")
            service.steer(conversation.id, "active-1", "direction")
            service.cancel(conversation.id, "active-1")
            service.cancel(conversation.id, "active-1")

            current = service.get(conversation.id)

        self.assertEqual([("native-root", "active-1", "direction")], host.steers)
        self.assertEqual([("native-root", "active-1")], host.interrupts)
        self.assertEqual("CANCELLED", current.status)

    def test_plan_review_execute_mode_switch_survives_resume_and_degrades_explicitly(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            host = ContinuityHost()
            service = ConversationService(StateDatabase(root), {"fixture": host})
            conversation = service.start(SessionSnapshot(
                "fixture", "fake", "model", "hash", (), "execute", "never",
            ))

            planned = service.switch_mode(conversation.id, "plan")
            reviewed = service.switch_mode(conversation.id, "review")
            restarted = ConversationService(StateDatabase(root), {"fixture": host})
            executed = restarted.switch_mode(conversation.id, "execute")

            self.assertEqual("plan", planned.snapshot.mode)
            self.assertEqual("review", reviewed.snapshot.mode)
            self.assertEqual("execute", executed.snapshot.mode)
            self.assertEqual("execute", restarted.resume(conversation.id).snapshot.mode)

            host.values = frozenset({"start", "resume", "turn"})
            degraded = restarted.switch_mode(conversation.id, "review", allow_degraded=True)
            self.assertEqual("execute", degraded.snapshot.mode)
            self.assertEqual("review", degraded.snapshot.extensions["degraded_mode"])
            with self.assertRaisesRegex(ConversationConflict, "does not support mode"):
                restarted.switch_mode(conversation.id, "plan", allow_degraded=False)

    def test_metrics_count_host_reported_repeated_bytes(self) -> None:
        class RepeatingHost(ContinuityHost):
            def turn(self, session, request):
                result = super().turn(session, request)
                return replace(result, request_bytes=result.request_bytes + 100)

        with tempfile.TemporaryDirectory() as raw_tmp:
            host = RepeatingHost()
            service = ConversationService(StateDatabase(Path(raw_tmp)), {"continuity": host})
            conversation = service.start(SessionSnapshot("continuity", "fake", "model", "hash", (), "normal", "never"))
            service.turn(conversation.id, "one")
            service.turn(conversation.id, "two")
            metrics = service.metrics(conversation.id)

        self.assertEqual(200, metrics.repeated_input_bytes)

    def test_host_without_native_state_receives_budgeted_persisted_history(self) -> None:
        class StatelessHost(ContinuityHost):
            def capabilities(self):
                from runtime.adapters.hosts.base import HostCapabilities
                return HostCapabilities("stateless", "1", frozenset({"start", "turn"}))

            def turn(self, session, request):
                self.requests.append((session.native_session_id, request.text, dict(request.metadata)))
                number = len(self.requests)
                return HostTurnResult(session, f"turn-{number}", "SUCCESS", f"answer-{number}",
                                      request_bytes=len(request.text.encode("utf-8")))

        with tempfile.TemporaryDirectory() as raw_tmp:
            host = StatelessHost()
            service = ConversationService(StateDatabase(Path(raw_tmp)), {"stateless": host})
            conversation = service.start(SessionSnapshot(
                "stateless", "fake", "model", "hash", (), "normal", "never",
                {"context_window": 80, "reserved_output": 20},
            ))
            service.turn(conversation.id, "first fact: alpha")
            service.turn(conversation.id, "what was the first fact?")

        second_text = host.requests[1][1]
        second_metadata = host.requests[1][2]
        self.assertIn("first fact: alpha", second_text)
        self.assertIn("answer-1", second_text)
        self.assertIn("what was the first fact?", second_text)
        self.assertEqual("assembled", second_metadata["runtime_context_mode"])
        self.assertLessEqual(second_metadata["runtime_estimated_tokens"], 80)

    def test_stateless_host_rejects_unknown_context_window_before_transport(self) -> None:
        class StatelessHost(ContinuityHost):
            def capabilities(self):
                from runtime.adapters.hosts.base import HostCapabilities
                return HostCapabilities("stateless", "1", frozenset({"start", "turn"}))

        with tempfile.TemporaryDirectory() as raw_tmp:
            host = StatelessHost()
            service = ConversationService(StateDatabase(Path(raw_tmp)), {"stateless": host})
            conversation = service.start(SessionSnapshot(
                "stateless", "fake", "unknown-model", "hash", (), "normal", "never",
            ))

            with self.assertRaisesRegex(ConversationConflict, "context window is unknown"):
                service.turn(conversation.id, "must fail before transport")

            self.assertEqual([], host.requests)

    def test_compacted_summary_preserves_task_decision_against_full_history(self) -> None:
        class DecisionHost(ContinuityHost):
            def capabilities(self):
                from runtime.adapters.hosts.base import HostCapabilities
                return HostCapabilities("stateless", "1", frozenset({"start", "turn"}))

            def turn(self, session, request):
                self.requests.append((session.native_session_id, request.text, dict(request.metadata)))
                text = request.text
                decision = {
                    "goal": "ship-report" if "goal=ship-report" in text else "unknown",
                    "constraint": "no-network" if "constraint=no-network" in text else "unknown",
                    "action": "verify" if "verify now" in text else "unknown",
                }
                return HostTurnResult(session, f"turn-{len(self.requests)}", "SUCCESS",
                                      json.dumps(decision, sort_keys=True))

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            full_host = DecisionHost()
            full_service = ConversationService(StateDatabase(root / "full"), {"stateless": full_host})
            full = full_service.start(SessionSnapshot(
                "stateless", "fake", "model", "full", (), "normal", "never",
                {"context_window": 4000, "reserved_output": 100},
            ))
            full_service.turn(full.id, "goal=ship-report constraint=no-network")
            for index in range(12):
                full_service.turn(full.id, f"noise-{index}-" + "x" * 200)
            full_result = full_service.turn(full.id, "verify now")

            compact_host = DecisionHost()
            compact_service = ConversationService(StateDatabase(root / "compact"), {"stateless": compact_host})
            compact = compact_service.start(SessionSnapshot(
                "stateless", "fake", "model", "compact", (), "normal", "never",
                {"context_window": 120, "reserved_output": 30,
                 "summary": "goal=ship-report constraint=no-network"},
            ))
            for index in range(12):
                compact_service.turn(compact.id, f"noise-{index}-" + "x" * 200)
            compact_result = compact_service.turn(compact.id, "verify now")

        self.assertEqual(json.loads(full_result.output_text), json.loads(compact_result.output_text))
        compact_metadata = compact_host.requests[-1][2]
        self.assertTrue(compact_metadata["runtime_omitted_context_ids"])
        self.assertIn("goal=ship-report", compact_host.requests[-1][1])


if __name__ == "__main__":
    unittest.main()
