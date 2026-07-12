from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Mapping

from runtime.api_transcript import append_api_message
from runtime.codex_cli import CodexRunResult, _redacted_env
from runtime.services.conversations import ConversationService, SessionSnapshot


class HostConversationExecutor:
    """CodexCLI-compatible model executor backed by one persistent Host conversation per runtime session."""

    def __init__(self, conversations: ConversationService, *, host_name: str, provider_name: str,
                 model: str, host_configuration: Mapping[str, Any] = None,
                 process_env: Mapping[str, str] = None, observability=None,
                 context_window: int = 0) -> None:
        self.conversations = conversations
        self.host_name = host_name
        self.provider_name = provider_name
        self.model = model
        self.host_configuration = dict(host_configuration or {})
        self.process_env = dict(process_env or {})
        self.observability = observability
        self.context_window = int(context_window or 0)
        self._lock = threading.RLock()
        self._known_sessions: set[str] = set()
        self._conversation_ids: dict[str, str] = {}
        self._active_turns: dict[str, str] = {}
        self._pending_cancel: set[str] = set()
        self._session_locks: dict[str, threading.RLock] = {}

    def register_session(self, session_id: str) -> None:
        with self._lock:
            self._known_sessions.add(session_id)
            self._session_locks.setdefault(session_id, threading.RLock())

    def conversation_id(self, session_id: str) -> str:
        with self._lock:
            return self._conversation_ids.get(session_id, "")

    def attach_session(self, session_id: str, conversation_id: str) -> str:
        conversation = self.conversations.get(conversation_id)
        if conversation.snapshot.host != self.host_name:
            raise ValueError(
                f"conversation host {conversation.snapshot.host!r} does not match {self.host_name!r}"
            )
        resumed = self.conversations.resume(conversation_id)
        with self._lock:
            self._known_sessions.add(session_id)
            self._session_locks.setdefault(session_id, threading.RLock())
            self._conversation_ids[session_id] = resumed.id
        return resumed.id

    def cancel_session(self, session_id: str) -> bool:
        with self._lock:
            if session_id not in self._known_sessions:
                return False
            conversation_id = self._conversation_ids.get(session_id)
            active_turn = self._active_turns.get(session_id)
            if not conversation_id or not active_turn:
                self._pending_cancel.add(session_id)
                return True
        self.conversations.cancel(conversation_id, active_turn)
        return True

    def exec_prompt(self, *, session, label: str, workdir: Path, prompt: str,
                    output_schema: Path = None, dry_run: bool = False,
                    timeout_seconds: int = None, stall_timeout_seconds: int = None,
                    retry_attempts: int = None, retry_backoff_seconds: float = None,
                    model: str = None, reasoning_effort: str = None) -> CodexRunResult:
        del stall_timeout_seconds, retry_attempts, retry_backoff_seconds
        self.register_session(session.id)
        path_label = _safe_label(label)
        prompt_path = session.write_text(f"{path_label}/prompt.md", prompt)
        stdout_path = session.path(f"{path_label}/stdout.jsonl")
        stderr_path = session.path(f"{path_label}/stderr.txt")
        last_message_path = session.path(f"{path_label}/last-message.md")
        command = ["runtime-host", self.host_name, "turn"]
        session.event("host.prepare", f"Prepared host turn: {label}", host=self.host_name)
        append_api_message(session, role="user", label=label, content=prompt, source_path=prompt_path,
                           metadata={"host": self.host_name, "workdir": str(workdir)})
        if dry_run:
            stdout_path.write_text("", encoding="utf-8")
            stderr_path.write_text("", encoding="utf-8")
            session.write_json(f"{path_label}/dry-run-command.json", {
                "command": command, "host": self.host_name, "workdir": str(workdir),
                "env": _redacted_env(self.process_env),
            })
            return CodexRunResult(label, command, 0, prompt_path, stdout_path, stderr_path,
                                  last_message_path, terminal_event="dry_run", dry_run=True)

        with self._session_lock(session.id):
            conversation_id = self._ensure_conversation(
                session.id, workdir=workdir, model=model or self.model,
                reasoning_effort=reasoning_effort,
            )

            def on_started(native_turn_id: str) -> None:
                with self._lock:
                    self._active_turns[session.id] = native_turn_id
                    cancelled = session.id in self._pending_cancel
                    self._pending_cancel.discard(session.id)
                self.conversations.set_active_turn(conversation_id, native_turn_id)
                if cancelled:
                    self.conversations.cancel(conversation_id, native_turn_id)

            structured_output = None
            if output_schema is not None:
                structured_output = json.loads(Path(output_schema).read_text(encoding="utf-8"))
            timed_out = threading.Event()
            timer = None
            if timeout_seconds is not None and float(timeout_seconds) > 0:
                def interrupt_on_timeout() -> None:
                    timed_out.set()
                    self.cancel_session(session.id)

                timer = threading.Timer(float(timeout_seconds), interrupt_on_timeout)
                timer.daemon = True
                timer.start()
            try:
                turn = self.conversations.turn(
                    conversation_id, prompt, structured_output=structured_output,
                    metadata={"_runtime_on_turn_started": on_started},
                )
            finally:
                if timer is not None:
                    timer.cancel()
                with self._lock:
                    self._active_turns.pop(session.id, None)
            current = self.conversations.get(conversation_id)

        status = "TIMEOUT" if timed_out.is_set() else ("CANCELLED" if current.status == "CANCELLED" else turn.status)
        returncode = 0 if status == "SUCCESS" else (124 if status == "TIMEOUT" else (130 if status == "CANCELLED" else 2))
        terminal_event = {
            "SUCCESS": "turn.completed", "CANCELLED": "turn.cancelled", "TIMEOUT": "turn.timeout",
        }.get(status, "turn.failed")
        host_error = _host_error(turn.events)
        failure_reason = "" if returncode == 0 else (
            f"host turn timed out after {timeout_seconds} seconds"
            if status == "TIMEOUT" else f"host turn status {status}"
        )
        if host_error:
            failure_reason = f"{failure_reason}: {host_error}"
        last_message_path.write_text(turn.output_text, encoding="utf-8")
        stderr_path.write_text("" if returncode == 0 else f"{failure_reason}\n", encoding="utf-8")
        stdout_path.write_text("".join(
            json.dumps(dict(event), ensure_ascii=False, default=str) + "\n" for event in turn.events
        ), encoding="utf-8")
        session.event("host.finish", f"Host turn finished: {label}", host=self.host_name,
                      conversation_id=conversation_id, native_turn_id=turn.native_turn_id,
                      status=status, returncode=returncode)
        if self.observability is not None:
            trace = self.observability.ensure_trace(
                session.id, attributes={"host": self.host_name, "provider": self.provider_name},
            )
            self.observability.record_span(
                trace.id, parent_span_id=trace.root_span_id, kind="provider",
                name=self.provider_name, status=status,
                usage=turn.usage, cost={"status": "unknown"},
                attributes={
                    "conversation_id": conversation_id,
                    "native_turn_id": turn.native_turn_id,
                    "host": self.host_name,
                    "model": model or self.model,
                    "usage_status": "known" if turn.usage else "unknown",
                },
            )
        append_api_message(session, role="assistant", label=label, content=turn.output_text,
                           source_path=last_message_path,
                           metadata={"host": self.host_name, "conversation_id": conversation_id,
                                     "native_turn_id": turn.native_turn_id, "status": status})
        return CodexRunResult(
            label, command, returncode, prompt_path, stdout_path, stderr_path, last_message_path,
            raw_returncode=returncode, terminal_event=terminal_event,
            failure_reason=failure_reason,
        )

    def _ensure_conversation(self, session_id: str, *, workdir: Path, model: str,
                             reasoning_effort: str = None) -> str:
        with self._lock:
            existing = self._conversation_ids.get(session_id)
            if existing:
                return existing
        configuration = {**self.host_configuration, "cwd": str(Path(workdir).resolve())}
        conversation = self.conversations.start(SessionSnapshot(
            self.host_name, self.provider_name, model, session_id, (), "normal", "never",
            {"host_configuration": configuration, "reasoning_effort": reasoning_effort or "",
             "context_window": self.context_window},
        ))
        with self._lock:
            existing = self._conversation_ids.setdefault(session_id, conversation.id)
        return existing

    def _session_lock(self, session_id: str) -> threading.RLock:
        with self._lock:
            return self._session_locks.setdefault(session_id, threading.RLock())


def _safe_label(value: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in value)
    return safe.strip("-") or "host-turn"


def _host_error(events) -> str:
    retryable = []
    terminal = []
    for event in events:
        params = event.get("params", {}) if isinstance(event, Mapping) else {}
        error = params.get("error")
        if not error and isinstance(params.get("turn"), Mapping):
            error = params["turn"].get("error")
        if isinstance(error, Mapping):
            message = str(error.get("message") or "").strip()
        else:
            message = str(error or "").strip()
        if not message:
            continue
        (retryable if params.get("willRetry") else terminal).append(message)
    values = terminal or retryable
    return values[-1] if values else ""
