from __future__ import annotations

import time
from typing import Any, Mapping

from runtime.adapters.ports import AdapterCategory, AdapterDescriptor

from .base import HostCapabilities, HostSession, HostTurnRequest, HostTurnResult


CODEX_HOST_CAPABILITIES = frozenset({
    "start", "resume", "fork", "turn", "steer", "interrupt", "cancel", "approval", "plan",
    "review", "goal", "multi_agent", "browser", "computer", "usage",
})


class CodexAppServerHostAdapter:
    def __init__(self, *, rpc, wait_for_completion: bool = False, timeout_seconds: float = 120.0) -> None:
        self.rpc = rpc
        self.wait_for_completion = wait_for_completion
        self.timeout_seconds = timeout_seconds

    def describe(self) -> AdapterDescriptor:
        return AdapterDescriptor(AdapterCategory.HOST, "codex-app-server", "0.142.4", CODEX_HOST_CAPABILITIES)

    def capabilities(self) -> HostCapabilities:
        return HostCapabilities("codex-app-server", "0.142.4", CODEX_HOST_CAPABILITIES)

    def start(self, configuration: Mapping[str, Any]) -> HostSession:
        params = _codex_configuration(configuration)
        result = self.rpc.request("thread/start", params)
        return _session(result, configuration)

    def resume(self, session: HostSession) -> HostSession:
        params = {"threadId": session.native_session_id, **_codex_configuration(session.configuration)}
        return _session(self.rpc.request("thread/resume", params), session.configuration)

    def fork(self, session: HostSession) -> HostSession:
        params = {"threadId": session.native_session_id, **_codex_configuration(session.configuration)}
        result = _session(self.rpc.request("thread/fork", params), session.configuration)
        return HostSession(**{**result.__dict__, "parent_native_session_id": session.native_session_id})

    def list_mcp_servers(self, session: HostSession):
        result = self.rpc.request("mcpServerStatus/list", {
            "threadId": session.native_session_id,
            "detail": "full",
        })
        return tuple(result.get("data", ()))

    def wait_for_mcp_server(self, session: HostSession, name: str, *, required_tools=(),
                            timeout_seconds: float = 10.0):
        deadline = time.monotonic() + timeout_seconds
        last = None
        while time.monotonic() < deadline:
            servers = self.list_mcp_servers(session)
            last = next((item for item in servers if item.get("name") == name), None)
            tools = (last or {}).get("tools", {})
            if last is not None and all(tool in tools for tool in required_tools):
                return last
            time.sleep(0.05)
        raise TimeoutError(f"MCP server did not become ready: {name}; last_status={last!r}")

    def call_mcp_tool(self, session: HostSession, server: str, tool: str,
                      arguments: Mapping[str, Any] = None):
        return self.rpc.request("mcpServer/tool/call", {
            "threadId": session.native_session_id,
            "server": server,
            "tool": tool,
            "arguments": dict(arguments or {}),
        })

    def turn(self, session: HostSession, request: HostTurnRequest) -> HostTurnResult:
        params = {"threadId": session.native_session_id,
                  "input": [{"type": "text", "text": request.text}]}
        if request.structured_output is not None:
            params["outputSchema"] = request.structured_output
        result = self.rpc.request("turn/start", params)
        turn = result.get("turn", {})
        turn_id = str(turn.get("id", ""))
        callback = request.metadata.get("_runtime_on_turn_started")
        if callable(callback):
            callback(turn_id)
        if not self.wait_for_completion:
            return HostTurnResult(session, turn_id, str(turn.get("status", "running")),
                                  request_bytes=len(request.text.encode("utf-8")))
        completed = self._wait_for_turn(turn_id)
        completed_turn = completed.get("params", {}).get("turn", {})
        pending = self.rpc.drain_notifications(
            predicate=lambda value: str(value.get("params", {}).get("turnId", "")) == turn_id,
        )
        events = (*pending, completed)
        items = list(completed_turn.get("items", ()))
        items.extend(
            value.get("params", {}).get("item", {}) for value in pending
            if value.get("method") == "item/completed"
        )
        messages = []
        for item in items:
            if not isinstance(item, dict) or item.get("type") != "agentMessage" or not item.get("text"):
                continue
            message = str(item["text"])
            if message not in messages:
                messages.append(message)
        text = "\n".join(messages)
        status = _turn_status(str(completed_turn.get("status", "failed")))
        return HostTurnResult(session, str(completed_turn.get("id") or turn_id), status, text,
                              events=tuple(dict(item) for item in events),
                              request_bytes=len(request.text.encode("utf-8")))

    def _wait_for_turn(self, turn_id: str):
        return self.rpc.wait_notification(
            "turn/completed", timeout_seconds=self.timeout_seconds,
            predicate=lambda value: str(value.get("params", {}).get("turn", {}).get("id", "")) == turn_id,
        )

    def steer(self, session: HostSession, native_turn_id: str, text: str) -> HostTurnResult:
        result = self.rpc.request("turn/steer", {
            "threadId": session.native_session_id, "expectedTurnId": native_turn_id,
            "input": [{"type": "text", "text": text}],
        })
        return HostTurnResult(session, str(result.get("turnId", native_turn_id)), "running")

    def interrupt(self, session: HostSession, native_turn_id: str) -> None:
        self.rpc.request("turn/interrupt", {"threadId": session.native_session_id, "turnId": native_turn_id})

    cancel = interrupt

    def fork_at(self, session: HostSession, *, through_sequence: int, total_turns: int) -> HostSession:
        child = self.fork(session)
        drop = total_turns - through_sequence
        if drop > 0:
            self.rpc.request("thread/rollback", {"threadId": child.native_session_id, "numTurns": drop})
        return child


def _codex_configuration(value: Mapping[str, Any]) -> dict:
    aliases = {"approval_policy": "approvalPolicy", "model_provider": "modelProvider",
               "runtime_workspace_roots": "runtimeWorkspaceRoots"}
    allowed = {"cwd", "model", "approval_policy", "model_provider", "sandbox", "baseInstructions",
               "developerInstructions", "runtime_workspace_roots", "permissions"}
    return {aliases.get(key, key): item for key, item in value.items() if key in allowed and item is not None}


def _session(result, configuration) -> HostSession:
    thread = result.get("thread", {})
    return HostSession("codex-app-server", str(thread["id"]), result.get("model"),
                       result.get("modelProvider"), configuration=dict(configuration))


def _turn_status(value: str) -> str:
    normalized = value.lower()
    if normalized == "completed":
        return "SUCCESS"
    if normalized in {"interrupted", "cancelled", "canceled"}:
        return "CANCELLED"
    return "FAILED"
