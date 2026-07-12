from __future__ import annotations

import sys
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.hosts.base import HostCapabilityError, HostSession, HostTurnRequest
from runtime.adapters.hosts.claude_code import ClaudeCodeHostAdapter, parse_claude_stream
from runtime.adapters.hosts.codex_app_server import CodexAppServerHostAdapter
from runtime.adapters.hosts.standalone import StandaloneHostAdapter
from runtime.adapters.providers.base import ProviderRequest, ProviderResult


class FakeRPC:
    def __init__(self):
        self.calls = []

    def request(self, method, params):
        self.calls.append((method, params))
        if method == "thread/start":
            return {"thread": {"id": "codex-thread"}, "model": "gpt-test", "modelProvider": "openai"}
        if method == "thread/resume":
            return {"thread": {"id": params["threadId"]}, "model": "gpt-test", "modelProvider": "openai"}
        if method == "thread/fork":
            return {"thread": {"id": "codex-child"}, "model": "gpt-test", "modelProvider": "openai"}
        if method in {"turn/start", "turn/steer"}:
            return {"turn": {"id": "turn-1"}} if method == "turn/start" else {"turnId": "turn-1"}
        return {}


class FakeProvider:
    def __init__(self):
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        return ProviderResult.from_events("fake", (
            {"type": "text_delta", "text": "ok"},
            {"type": "completed", "response_id": f"r{len(self.requests)}", "conversation_id": "conv"},
        ))


class HostContractTests(unittest.TestCase):
    def test_codex_host_maps_lifecycle_to_app_server(self) -> None:
        rpc = FakeRPC()
        host = CodexAppServerHostAdapter(rpc=rpc)
        session = host.start({"cwd": "/tmp/project", "model": "gpt-test", "approval_policy": "never"})
        resumed = host.resume(session)
        child = host.fork(session)
        turn = host.turn(session, HostTurnRequest("hello"))
        host.steer(session, turn.native_turn_id, "new direction")
        host.interrupt(session, turn.native_turn_id)

        self.assertEqual("codex-thread", session.native_session_id)
        self.assertEqual("codex-thread", resumed.native_session_id)
        self.assertEqual("codex-child", child.native_session_id)
        self.assertEqual(["thread/start", "thread/resume", "thread/fork", "turn/start", "turn/steer", "turn/interrupt"],
                         [method for method, _ in rpc.calls])
        self.assertEqual([{"type": "text", "text": "hello"}], rpc.calls[3][1]["input"])

    def test_codex_host_waits_for_completed_turn_and_returns_agent_text(self) -> None:
        class CompletingRPC(FakeRPC):
            def wait_notification(self, method, timeout_seconds=None, predicate=None):
                self.calls.append(("wait_notification", {"method": method}))
                value = {"method": "turn/completed", "params": {"threadId": "codex-thread", "turn": {
                    "id": "turn-1", "status": "completed", "items": [
                        {"id": "message-1", "type": "agentMessage", "text": "FINAL TEXT"},
                    ],
                }}}
                self.predicate_matched = predicate(value) if predicate else None
                return value

            def drain_notifications(self, predicate=None):
                values = ({"method": "item/completed", "params": {"turnId": "turn-1", "item": {
                    "id": "message-2", "type": "agentMessage", "text": "ITEM TEXT",
                }}},)
                return tuple(value for value in values if predicate is None or predicate(value))

        rpc = CompletingRPC()
        host = CodexAppServerHostAdapter(rpc=rpc, wait_for_completion=True, timeout_seconds=5)
        session = host.start({"cwd": "/tmp/project"})

        result = host.turn(session, HostTurnRequest("hello"))

        self.assertEqual("SUCCESS", result.status)
        self.assertEqual("FINAL TEXT\nITEM TEXT", result.text)
        self.assertEqual("turn-1", result.native_turn_id)
        self.assertEqual("turn/completed", result.events[-1]["method"])
        self.assertTrue(rpc.predicate_matched)

    def test_claude_host_builds_stable_session_commands(self) -> None:
        host = ClaudeCodeHostAdapter(executable="claude")
        session = host.start({"cwd": "/tmp/project", "model": "sonnet", "permission_mode": "plan"},
                             native_session_id="00000000-0000-4000-8000-000000000001")
        first = host.build_turn_command(session)
        resumed = host.build_turn_command(session, resume=True)
        forked = host.build_turn_command(session, resume=True, fork=True)

        self.assertIn("--input-format=stream-json", first)
        self.assertIn("--output-format=stream-json", first)
        self.assertIn("--verbose", first)
        self.assertIn("--safe-mode", first)
        self.assertIn("--session-id", first)
        self.assertIn("--resume", resumed)
        self.assertIn("--fork-session", forked)

    def test_claude_stream_parser_returns_result_usage_and_session(self) -> None:
        result = parse_claude_stream((
            {"type": "stream_event", "event": {"type": "content_block_delta",
             "delta": {"type": "text_delta", "text": "O"}}, "session_id": "session"},
            {"type": "stream_event", "event": {"type": "content_block_delta",
             "delta": {"type": "text_delta", "text": "K"}}, "session_id": "session"},
            {"type": "result", "subtype": "success", "result": "OK", "session_id": "session",
             "usage": {"input_tokens": 2, "output_tokens": 1}},
        ), request_bytes=5)
        self.assertEqual("OK", result.text)
        self.assertEqual("session", result.session.native_session_id)
        self.assertIsNotNone(result.session.native_response_id)
        self.assertEqual(2, result.usage["input_tokens"])
        self.assertEqual(5, result.request_bytes)

    def test_claude_first_turn_uses_session_id_then_resume(self) -> None:
        class Runner:
            def __init__(self):
                self.commands = []

            def turn(self, command, session, request):
                self.commands.append(command)
                return HostTurnResult(replace(session, native_response_id="persisted"), "turn", "SUCCESS", "ok")

        from dataclasses import replace
        from runtime.adapters.hosts.base import HostTurnResult
        runner = Runner()
        host = ClaudeCodeHostAdapter(executable="claude", runner=runner)
        session = host.start({}, native_session_id="00000000-0000-4000-8000-000000000001")
        first = host.turn(session, HostTurnRequest("one"))
        host.turn(first.session, HostTurnRequest("two"))

        self.assertIn("--session-id", runner.commands[0])
        self.assertNotIn("--resume", runner.commands[0])
        self.assertIn("--resume", runner.commands[1])

    def test_standalone_uses_incremental_provider_state(self) -> None:
        provider = FakeProvider()
        host = StandaloneHostAdapter(provider=provider, model="fake")
        session = host.start({})
        first = host.turn(session, HostTurnRequest("one"))
        second = host.turn(first.session, HostTurnRequest("two"))

        self.assertIsNone(provider.requests[0].previous_response_id)
        self.assertEqual("r1", provider.requests[1].previous_response_id)
        self.assertEqual("conv", second.session.native_session_id)

    def test_unsupported_host_operation_is_explicit(self) -> None:
        host = ClaudeCodeHostAdapter(executable="claude")
        session = host.start({}, native_session_id="00000000-0000-4000-8000-000000000001")
        with self.assertRaises(HostCapabilityError):
            host.steer(session, "turn", "direction")


if __name__ == "__main__":
    unittest.main()
