from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.hosts.base import HostCapabilities, HostSession, HostTurnResult
from runtime.services.conversations import ConversationService
from runtime.services.host_executor import HostConversationExecutor
from runtime.session import RuntimeSession
from runtime.state.database import StateDatabase
from runtime.services.observability import ObservabilityService


class ExecutorHost:
    def __init__(self) -> None:
        self.starts = 0
        self.turns = []
        self.interrupts = []
        self.resumes = []

    def capabilities(self):
        return HostCapabilities("executor", "1", frozenset({"start", "resume", "turn", "cancel"}))

    def start(self, configuration):
        self.starts += 1
        return HostSession("executor", "native-root", configuration.get("model"), "fake",
                           configuration=dict(configuration))

    def resume(self, session):
        self.resumes.append(session.native_session_id)
        return session
    def fork(self, session): return replace(session, native_session_id="fork")

    def turn(self, session, request):
        self.turns.append((session.native_session_id, request.text, dict(request.metadata)))
        callback = request.metadata.get("_runtime_on_turn_started")
        if callback:
            callback(f"native-turn-{len(self.turns)}")
        return HostTurnResult(session, f"native-turn-{len(self.turns)}", "SUCCESS",
                              f"answer-{len(self.turns)}", {"input_tokens": 2, "output_tokens": 1},
                              request_bytes=len(request.text.encode("utf-8")))

    def steer(self, session, native_turn_id, text): raise NotImplementedError
    def interrupt(self, session, native_turn_id): self.interrupts.append((session.native_session_id, native_turn_id))


class HostConversationExecutorTests(unittest.TestCase):
    def test_two_exec_prompts_share_one_native_conversation_and_codex_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            host = ExecutorHost()
            conversations = ConversationService(StateDatabase(root / "state"), {"executor": host})
            executor = HostConversationExecutor(
                conversations, host_name="executor", provider_name="fake", model="model",
                host_configuration={"cwd": str(root)},
            )
            session = RuntimeSession(root, "host-executor")
            executor.register_session(session.id)

            first = executor.exec_prompt(session=session, label="step-1", workdir=root, prompt="one")
            second = executor.exec_prompt(session=session, label="step-2", workdir=root, prompt="two")
            first_message = first.last_message
            second_message = second.last_message
            stdout_exists = second.stdout_path.exists()
            conversation_id = executor.conversation_id(session.id)

        self.assertEqual(1, host.starts)
        self.assertEqual(["native-root", "native-root"], [item[0] for item in host.turns])
        self.assertEqual("answer-1", first_message)
        self.assertEqual("answer-2", second_message)
        self.assertEqual(0, second.returncode)
        self.assertTrue(stdout_exists)
        self.assertTrue(conversation_id)

    def test_cancel_interrupts_only_active_runtime_session(self) -> None:
        started = threading.Event()
        release = threading.Event()

        class SlowHost(ExecutorHost):
            def turn(self, session, request):
                callback = request.metadata.get("_runtime_on_turn_started")
                if callback:
                    callback("slow-turn")
                started.set()
                release.wait(timeout=2)
                return HostTurnResult(session, "slow-turn", "CANCELLED")

            def interrupt(self, session, native_turn_id):
                super().interrupt(session, native_turn_id)
                release.set()

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            host = SlowHost()
            executor = HostConversationExecutor(
                ConversationService(StateDatabase(root / "state"), {"executor": host}),
                host_name="executor", provider_name="fake", model="model",
            )
            session = RuntimeSession(root, "cancel-host")
            executor.register_session(session.id)
            result = []
            thread = threading.Thread(target=lambda: result.append(executor.exec_prompt(
                session=session, label="slow", workdir=root, prompt="wait",
            )))
            thread.start()
            self.assertTrue(started.wait(timeout=1))

            self.assertTrue(executor.cancel_session(session.id))
            thread.join(timeout=2)

        self.assertEqual([("native-root", "slow-turn")], host.interrupts)
        self.assertEqual(130, result[0].returncode)

    def test_timeout_interrupts_active_turn_and_is_classified_as_124(self) -> None:
        release = threading.Event()

        class TimeoutHost(ExecutorHost):
            def turn(self, session, request):
                callback = request.metadata.get("_runtime_on_turn_started")
                if callback:
                    callback("timeout-turn")
                release.wait(timeout=2)
                return HostTurnResult(session, "timeout-turn", "CANCELLED")

            def interrupt(self, session, native_turn_id):
                super().interrupt(session, native_turn_id)
                release.set()

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            host = TimeoutHost()
            executor = HostConversationExecutor(
                ConversationService(StateDatabase(root / "state"), {"executor": host}),
                host_name="executor", provider_name="fake", model="model",
            )
            session = RuntimeSession(root, "timeout-host")
            result = executor.exec_prompt(
                session=session, label="timeout", workdir=root, prompt="wait", timeout_seconds=0.05,
            )

        self.assertEqual([("native-root", "timeout-turn")], host.interrupts)
        self.assertEqual(124, result.returncode)
        self.assertEqual("turn.timeout", result.terminal_event)
        self.assertIn("timed out", result.failure_reason)

    def test_failed_turn_preserves_host_error_in_diagnostics(self) -> None:
        class FailingHost(ExecutorHost):
            def turn(self, session, request):
                callback = request.metadata.get("_runtime_on_turn_started")
                if callback:
                    callback("failed-turn")
                return HostTurnResult(
                    session, "failed-turn", "FAILED", events=({
                        "method": "error",
                        "params": {"error": {"message": "upstream unavailable"}, "willRetry": False},
                    },),
                )

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            executor = HostConversationExecutor(
                ConversationService(StateDatabase(root / "state"), {"executor": FailingHost()}),
                host_name="executor", provider_name="fake", model="model",
            )
            session = RuntimeSession(root, "failed-host")
            result = executor.exec_prompt(session=session, label="failed", workdir=root, prompt="go")
            stderr = result.stderr_path.read_text(encoding="utf-8")

        self.assertEqual(2, result.returncode)
        self.assertIn("upstream unavailable", result.failure_reason)
        self.assertIn("upstream unavailable", stderr)

    def test_dry_run_evidence_preserves_nonsecret_host_env_and_redacts_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            executor = HostConversationExecutor(
                ConversationService(StateDatabase(root / "state"), {"executor": ExecutorHost()}),
                host_name="executor", provider_name="fake", model="model",
                process_env={"CODEX_HOME": "/runtime/home", "HTTP_PROXY": "http://proxy",
                             "OPENAI_API_KEY": "secret"},
            )
            session = RuntimeSession(root, "dry-env")
            executor.exec_prompt(session=session, label="dry", workdir=root, prompt="go", dry_run=True)
            evidence = __import__("json").loads(
                session.path("dry/dry-run-command.json").read_text(encoding="utf-8")
            )

        self.assertEqual("/runtime/home", evidence["env"]["CODEX_HOME"])
        self.assertEqual("http://proxy", evidence["env"]["HTTP_PROXY"])
        self.assertEqual("[REDACTED]", evidence["env"]["OPENAI_API_KEY"])

    def test_new_executor_attaches_runtime_session_to_persisted_native_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            host = ExecutorHost()
            database = StateDatabase(root / "state")
            first = HostConversationExecutor(
                ConversationService(database, {"executor": host}),
                host_name="executor", provider_name="fake", model="model",
            )
            first_session = RuntimeSession(root, "first")
            first.exec_prompt(session=first_session, label="first", workdir=root, prompt="one")
            conversation_id = first.conversation_id(first_session.id)

            restarted = HostConversationExecutor(
                ConversationService(database, {"executor": host}),
                host_name="executor", provider_name="fake", model="model",
            )
            resumed_session = RuntimeSession(root, "resumed")
            restarted.attach_session(resumed_session.id, conversation_id)
            result = restarted.exec_prompt(
                session=resumed_session, label="resumed", workdir=root, prompt="two",
            )
            result_message = result.last_message

        self.assertEqual(1, host.starts)
        self.assertEqual(["native-root"], host.resumes)
        self.assertEqual("answer-2", result_message)
        self.assertEqual(conversation_id, restarted.conversation_id(resumed_session.id))

    def test_provider_turn_automatically_records_session_trace_usage_and_status(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = StateDatabase(root / "state")
            observability = ObservabilityService(database)
            executor = HostConversationExecutor(
                ConversationService(database, {"executor": ExecutorHost()}),
                host_name="executor", provider_name="fake", model="model",
                observability=observability,
            )
            session = RuntimeSession(root, "observed-host")

            executor.exec_prompt(session=session, label="first", workdir=root, prompt="one")
            executor.exec_prompt(session=session, label="second", workdir=root, prompt="two")
            trace = observability.trace_for_session(session.id)

            self.assertEqual("runtime.session", trace.operation)
            provider_spans = [item for item in trace.spans if item.kind == "provider"]
            self.assertEqual(2, len(provider_spans))
            self.assertEqual(4, trace.usage["input_tokens"])
            self.assertTrue(all(item.status == "SUCCESS" for item in provider_spans))
            self.assertTrue(all(item.attributes["conversation_id"] for item in provider_spans))


if __name__ == "__main__":
    unittest.main()
