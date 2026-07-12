from __future__ import annotations

import json
import subprocess
import threading
import uuid
from dataclasses import replace
from typing import Any, Iterable, Mapping

from runtime.adapters.ports import AdapterCategory, AdapterDescriptor

from .base import HostCapabilities, HostCapabilityError, HostSession, HostTurnRequest, HostTurnResult


CLAUDE_HOST_CAPABILITIES = frozenset({
    "start", "resume", "fork", "turn", "interrupt", "cancel", "approval", "plan", "usage",
})


class ClaudeCodeHostAdapter:
    def __init__(self, *, executable: str = "claude", runner=None) -> None:
        self.executable = executable
        self.runner = runner

    def describe(self) -> AdapterDescriptor:
        return AdapterDescriptor(AdapterCategory.HOST, "claude-code", "2.1.177", CLAUDE_HOST_CAPABILITIES)

    def capabilities(self) -> HostCapabilities:
        return HostCapabilities("claude-code", "2.1.177", CLAUDE_HOST_CAPABILITIES)

    def start(self, configuration: Mapping[str, Any], *, native_session_id: str = None) -> HostSession:
        return HostSession("claude-code", native_session_id or str(uuid.uuid4()), configuration.get("model"),
                           "anthropic", configuration=dict(configuration))

    def resume(self, session: HostSession) -> HostSession:
        return session

    def fork(self, session: HostSession) -> HostSession:
        return HostSession("claude-code", str(uuid.uuid4()), session.model, session.provider,
                           parent_native_session_id=session.native_session_id,
                           configuration=session.configuration)

    def fork_at(self, session: HostSession, *, through_sequence: int, total_turns: int) -> HostSession:
        if through_sequence != total_turns:
            raise HostCapabilityError("claude-code cannot fork from an arbitrary historical turn")
        return self.fork(session)

    def build_turn_command(self, session: HostSession, *, resume: bool = False, fork: bool = False):
        command = [self.executable, "--print", "--input-format=stream-json", "--output-format=stream-json",
                   "--include-partial-messages", "--verbose", "--safe-mode", "--tools", ""]
        if resume:
            command.extend(["--resume", session.native_session_id])
            if fork:
                command.append("--fork-session")
        else:
            command.extend(["--session-id", session.native_session_id])
        config = session.configuration
        if config.get("model"):
            command.extend(["--model", str(config["model"])])
        if config.get("permission_mode"):
            command.extend(["--permission-mode", str(config["permission_mode"])])
        return command

    def turn(self, session: HostSession, request: HostTurnRequest) -> HostTurnResult:
        if self.runner is None:
            raise HostCapabilityError("claude-code turn requires a configured stream runner")
        callback = request.metadata.get("_runtime_on_turn_started")
        if callable(callback):
            callback(session.native_session_id)
        return self.runner.turn(
            self.build_turn_command(session, resume=session.native_response_id is not None), session, request,
        )

    def steer(self, session: HostSession, native_turn_id: str, text: str) -> HostTurnResult:
        raise HostCapabilityError("host claude-code does not support same-turn steer")

    def interrupt(self, session: HostSession, native_turn_id: str) -> None:
        if self.runner is None:
            raise HostCapabilityError("claude-code interrupt requires a configured stream runner")
        self.runner.interrupt(session, native_turn_id)

    cancel = interrupt


class ClaudeStreamRunner:
    def __init__(self, *, timeout_seconds: float = 120.0) -> None:
        self.timeout_seconds = timeout_seconds
        self._lock = threading.RLock()
        self._active = {}

    def turn(self, command, session: HostSession, request: HostTurnRequest) -> HostTurnResult:
        payload = {"type": "user", "message": {"role": "user", "content": [
            {"type": "text", "text": request.text},
        ]}}
        input_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, bufsize=1,
                                   cwd=session.configuration.get("cwd"))
        key = session.native_session_id
        with self._lock:
            self._active[key] = process
        try:
            stdout, stderr = process.communicate(input=input_text, timeout=self.timeout_seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
            raise TimeoutError(f"Claude stream turn timed out: {stderr}")
        finally:
            with self._lock:
                self._active.pop(key, None)
        events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
        if process.returncode != 0:
            raise RuntimeError(f"Claude stream turn failed ({process.returncode}): {stderr}")
        return parse_claude_stream(events, request_bytes=len(input_text.encode("utf-8")), session=session)

    def interrupt(self, session: HostSession, native_turn_id: str) -> None:
        with self._lock:
            process = self._active.get(session.native_session_id)
        if process is not None and process.poll() is None:
            process.terminate()


def parse_claude_stream(events: Iterable[Mapping[str, Any]], *, request_bytes: int,
                        session: HostSession = None) -> HostTurnResult:
    values = tuple(events)
    result = next((item for item in reversed(values) if item.get("type") == "result"), None)
    if result is None:
        raise ValueError("Claude stream ended without result event")
    session_id = str(result.get("session_id") or (session.native_session_id if session else ""))
    persisted_marker = str(result.get("uuid") or result.get("message_id") or "persisted")
    host_session = replace(session, native_session_id=session_id, native_response_id=persisted_marker) if session else HostSession(
        "claude-code", session_id, provider="anthropic", native_response_id=persisted_marker,
    )
    status = "FAILED" if result.get("is_error") or result.get("subtype") != "success" else "SUCCESS"
    return HostTurnResult(
        host_session, str(result.get("uuid") or result.get("message_id") or session_id), status,
        str(result.get("result") or ""), dict(result.get("usage") or {}), tuple(dict(item) for item in values),
        request_bytes,
    )
