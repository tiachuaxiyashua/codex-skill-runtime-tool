from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from runtime.services.decision_inbox import DecisionConflict, DecisionInboxService
from runtime.services.memory_scopes import MemoryConflict, MemoryScopeService
from runtime.state.database import StateDatabase
from runtime.orchestration.workflows import WorkflowService
from runtime.services.observability import ObservabilityService
from runtime.services.session_entities import SessionEntityConflict, SessionEntityService
from runtime.services.large_results import LargeResultStore
from runtime.services.checkpoints import CheckpointService
from runtime.state.repository import StateRepository
from runtime.adapters.tools.mcp.session import McpSessionSupervisor


class CoreReleaseClosureTests(unittest.TestCase):
    def test_checkpoint_rolls_back_session_tool_calls_and_explicit_files_after_restart(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            tracked = workspace / "tracked.txt"
            created_later = workspace / "created.txt"
            tracked.write_text("before", encoding="utf-8")
            database = StateDatabase(root / "state")
            repository = StateRepository(database)
            repository.upsert_session("session", label="work", status="running", metadata={"step": 1})
            with database.transaction(write=True) as connection:
                connection.execute(
                    "INSERT INTO tool_calls(id,session_id,tool,status,request_json,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    ("tool-before", "session", "write", "done", "{}", "now", "now"),
                )
            checkpoint = CheckpointService(database).create(
                "session", workspace=workspace, paths=(tracked, created_later), label="before-change",
            )

            repository.upsert_session("session", label="work", status="failed", metadata={"step": 2})
            with database.transaction(write=True) as connection:
                connection.execute(
                    "INSERT INTO tool_calls(id,session_id,tool,status,request_json,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    ("tool-after", "session", "write", "done", "{}", "now", "now"),
                )
            tracked.write_text("after", encoding="utf-8")
            created_later.write_text("new", encoding="utf-8")

            restored = CheckpointService(StateDatabase(root / "state")).rollback(checkpoint.id)
            session = repository.get_session("session")
            with database.transaction() as connection:
                tool_ids = tuple(row[0] for row in connection.execute(
                    "SELECT id FROM tool_calls WHERE session_id='session' ORDER BY id",
                ))
            tracked_text = tracked.read_text(encoding="utf-8")
            created_later_exists = created_later.exists()

        self.assertEqual("ROLLED_BACK", restored.status)
        self.assertEqual({"step": 1}, session["metadata"])
        self.assertEqual("running", session["status"])
        self.assertEqual(("tool-before",), tool_ids)
        self.assertEqual("before", tracked_text)
        self.assertFalse(created_later_exists)

    def test_decision_inbox_persists_multiple_questions_and_exactly_one_answer(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            first_service = DecisionInboxService(database)
            first = first_service.ask(
                "session", prompt="Choose provider", options=("openai", "anthropic"),
                idempotency_key="provider",
            )
            duplicate = first_service.ask(
                "session", prompt="Choose provider", options=("openai", "anthropic"),
                idempotency_key="provider",
            )
            second = first_service.ask(
                "session", prompt="Choose mode", options=("plan", "execute"),
                idempotency_key="mode",
            )

            restarted = DecisionInboxService(StateDatabase(Path(raw_tmp)))
            pending = restarted.pending("session")
            answered = restarted.answer(first.id, answer="openai", actor="user")

            self.assertEqual(first.id, duplicate.id)
            self.assertEqual((first.id, second.id), tuple(item.id for item in pending))
            self.assertEqual("ANSWERED", answered.status)
            self.assertEqual("openai", answered.answer)
            self.assertEqual((second.id,), tuple(item.id for item in restarted.pending("session")))
            with self.assertRaises(DecisionConflict):
                restarted.answer(first.id, answer="anthropic", actor="other")

    def test_decision_inbox_rejects_idempotency_payload_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = DecisionInboxService(StateDatabase(Path(raw_tmp)))
            service.ask("session", prompt="One", idempotency_key="same")
            with self.assertRaises(DecisionConflict):
                service.ask("session", prompt="Different", idempotency_key="same")

    def test_memory_scopes_isolate_promote_forget_and_prefer_artifact_fact(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            service = MemoryScopeService(database)
            session_fact = service.put(
                "session", "s1", "language", "python", source="model", expected_version=0,
            )
            service.put("session", "s2", "language", "rust", source="model", expected_version=0)
            promoted = service.promote(session_fact.id, target_scope="project", target_id="project")
            service.put(
                "project", "project", "language", "python-3.13", source="artifact",
                artifact_id="artifact-1", expected_version=promoted.version,
            )

            restarted = MemoryScopeService(StateDatabase(Path(raw_tmp)))
            effective = restarted.resolve((
                ("session", "s1"), ("project", "project"), ("user", "user"),
            ))

            self.assertEqual("python-3.13", effective["language"].value)
            self.assertEqual("artifact", effective["language"].source)
            self.assertEqual("rust", restarted.list_scope("session", "s2")[0].value)
            restarted.forget(effective["language"].id, expected_version=effective["language"].version)
            self.assertEqual("python", restarted.resolve((
                ("session", "s1"), ("project", "project"),
            ))["language"].value)

    def test_memory_scope_optimistic_conflict_does_not_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = MemoryScopeService(StateDatabase(Path(raw_tmp)))
            first = service.put("user", "u", "tone", "brief", source="user", expected_version=0)
            with self.assertRaises(MemoryConflict):
                service.put("user", "u", "tone", "verbose", source="model", expected_version=0)
            self.assertEqual("brief", service.get(first.id).value)

    def test_workflow_cache_prevents_concurrent_stampede_and_invalidates_input(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            calls = []
            lock = threading.Lock()

            def build(inputs):
                with lock:
                    calls.append(dict(inputs))
                time.sleep(0.1)
                return {"value": inputs["_runtime_inputs"]["value"]}

            service = WorkflowService(database, handlers={"build": build}, max_parallel=2)
            runs = [service.create(
                "same", ({"id": "build", "handler": "build", "cache": True,
                          "inputs": {"value": 1}},),
            ) for _ in range(2)]
            workers = [threading.Thread(target=service.run, args=(run.id,)) for run in runs]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=5)
            changed = service.create(
                "changed", ({"id": "build", "handler": "build", "cache": True,
                             "inputs": {"value": 2}},),
            )
            service.run(changed.id)

            self.assertTrue(all(not worker.is_alive() for worker in workers))
            self.assertEqual(2, len(calls), "same input executed more than once or changed input was not invalidated")
            same_results = [service.get(run.id).nodes["build"].result for run in runs]
            self.assertEqual(1, sum(bool(item.get("_runtime_cache_hit")) for item in same_results))
            self.assertEqual(2, service.get(changed.id).nodes["build"].result["value"])

    def test_observability_persists_trace_lineage_usage_cost_and_unknown_fields(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            service = ObservabilityService(database)
            root = service.start_trace("session", operation="skill.run", attributes={"vendor_extra": {"x": 1}})
            provider = service.record_span(
                root.id, parent_span_id=root.root_span_id, kind="provider", name="openai.responses",
                status="SUCCESS", usage={"input_tokens": 10, "output_tokens": 2},
                cost={"amount": None, "currency": "USD", "status": "unknown"},
                attributes={"response_id": "resp"},
            )
            tool = service.record_span(
                root.id, parent_span_id=provider.id, kind="tool", name="read_file",
                status="SUCCESS", usage={}, cost={}, attributes={"tool_call_id": "call"},
            )

            restarted = ObservabilityService(StateDatabase(Path(raw_tmp)))
            trace = restarted.get_trace(root.id)

            self.assertEqual((root.root_span_id, provider.id, tool.id), tuple(item.id for item in trace.spans))
            self.assertEqual(10, trace.usage["input_tokens"])
            self.assertEqual("unknown", trace.cost["status"])
            self.assertEqual({"x": 1}, trace.attributes["vendor_extra"])
            self.assertEqual(provider.id, trace.spans[-1].parent_span_id)

    def test_session_thread_turn_item_graph_survives_restart_with_stable_order(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            service = SessionEntityService(database)
            session = service.create_session("session", label="work", metadata={"component": "hash"})
            root_thread = service.create_thread("thread-root", session.id)
            child_thread = service.create_thread("thread-child", session.id, parent_id=root_thread.id)
            first_turn = service.create_turn("turn-1", root_thread.id, status="RUNNING")
            second_turn = service.create_turn("turn-2", root_thread.id, status="RUNNING")
            service.add_item("item-1", first_turn.id, type_="user", payload={"text": "one"})
            service.add_item("item-2", first_turn.id, type_="assistant", payload={"text": "two"})

            restarted = SessionEntityService(StateDatabase(Path(raw_tmp)))
            snapshot = restarted.snapshot(session.id)

            self.assertEqual("hash", snapshot.session["metadata"]["component"])
            self.assertEqual((root_thread.id, child_thread.id), tuple(item["id"] for item in snapshot.threads))
            self.assertEqual(root_thread.id, snapshot.threads[1]["parent_id"])
            self.assertEqual((1, 2), tuple(item["sequence"] for item in snapshot.turns))
            self.assertEqual((1, 2), tuple(item["sequence"] for item in snapshot.items))
            with self.assertRaises(SessionEntityConflict):
                restarted.create_thread("invalid", "other-session", parent_id=root_thread.id)

    def test_large_result_is_referenced_paged_searched_and_reopened(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root)
            rows = [
                {"id": index, "message": f"row-{index}", "payload": "x" * 300}
                for index in range(5000)
            ]
            store = LargeResultStore(root, database)
            reference = store.put(rows, media_type="application/json")

            first = store.page(reference.id, offset=0, limit=25)
            middle = store.page(reference.id, cursor=first.next_cursor, limit=25)
            matches = store.search(reference.id, "row-4321", limit=10)
            reopened = LargeResultStore(root, StateDatabase(root)).get(reference.id)

            self.assertGreater(reference.original_bytes, 1024 * 1024)
            self.assertLess(len(reference.to_context().encode("utf-8")), 1000)
            self.assertEqual(tuple(range(25)), tuple(item["id"] for item in first.items))
            self.assertEqual(tuple(range(25, 50)), tuple(item["id"] for item in middle.items))
            self.assertEqual(4321, matches[0]["value"]["id"])
            self.assertEqual(reference.digest, reopened.digest)

    def test_mcp_supervisor_reconnects_idempotent_request_without_per_turn_process(self) -> None:
        sessions = []

        class Session:
            def __init__(self, fail):
                self.fail = fail
                self.requests = []
                self.closed = False

            def initialize(self): return None
            def request(self, method, params):
                self.requests.append((method, dict(params)))
                if self.fail:
                    self.fail = False
                    raise BrokenPipeError("peer exited")
                return {"ok": True}
            def close(self): self.closed = True

        def factory(command, **kwargs):
            session = Session(fail=not sessions)
            sessions.append(session)
            return session

        supervisor = McpSessionSupervisor(
            ("fixture",), protocol_versions=("2025-11-25",),
            session_factory=factory, backoff_seconds=0,
        )

        result = supervisor.request("tools/list", {}, idempotent=True)

        self.assertEqual({"ok": True}, result)
        self.assertEqual(2, len(sessions))
        self.assertTrue(sessions[0].closed)
        self.assertFalse(sessions[1].closed)


if __name__ == "__main__":
    unittest.main()
