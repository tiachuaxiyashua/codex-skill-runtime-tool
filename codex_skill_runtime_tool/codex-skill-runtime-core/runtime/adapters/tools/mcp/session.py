from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, Tuple

from runtime.adapters.providers.base import validate_structured_output


class McpProtocolError(RuntimeError):
    pass


@dataclass(frozen=True)
class McpInfo:
    protocol_version: str
    server_info: Mapping[str, Any]
    capabilities: Mapping[str, Any]
    instructions: str = ""
    extensions: Mapping[str, Any] = field(default_factory=dict)


class McpSession:
    def __init__(self, process: subprocess.Popen, *, protocol_versions: Sequence[str],
                 sampling_handler=None, elicitation_handler=None, roots_handler=None,
                 timeout_seconds: float = 30.0, max_notifications: int = 1000,
                 max_server_request_depth: int = 4) -> None:
        self.process = process
        self.protocol_versions = tuple(protocol_versions)
        self.sampling_handler = sampling_handler
        self.elicitation_handler = elicitation_handler
        self.roots_handler = roots_handler
        self.timeout_seconds = timeout_seconds
        if max_server_request_depth < 1:
            raise ValueError("max_server_request_depth must be positive")
        self.max_server_request_depth = max_server_request_depth
        self._server_request_depth = threading.local()
        self.info: Optional[McpInfo] = None
        if max_notifications < 1:
            raise ValueError("max_notifications must be positive")
        self.notifications = deque(maxlen=max_notifications)
        self._next_id = 0
        self._responses = {}
        self._condition = threading.Condition(threading.RLock())
        self._write_lock = threading.RLock()
        self._stderr = []
        self._owned_process_group_id = self._detect_owned_process_group()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._stderr_reader = threading.Thread(target=self._stderr_loop, daemon=True)
        self._reader.start()
        self._stderr_reader.start()

    @classmethod
    def stdio(cls, command: Sequence[str], **kwargs) -> "McpSession":
        process_group = {}
        if os.name == "posix":
            process_group["start_new_session"] = True
        elif os.name == "nt":
            process_group["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        process = subprocess.Popen(list(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, bufsize=1, **process_group)
        return cls(process, **kwargs)

    def initialize(self) -> McpInfo:
        if self.info is not None:
            return self.info
        preferred = self.protocol_versions[0]
        result = self.request("initialize", {
            "protocolVersion": preferred,
            "capabilities": {"roots": {"listChanged": True}, "sampling": {}, "elicitation": {}, "tasks": {}},
            "clientInfo": {"name": "universal-agent-runtime", "version": "0.5"},
        }, initialize=False)
        negotiated = str(result.get("protocolVersion", ""))
        if negotiated not in self.protocol_versions:
            raise McpProtocolError(f"unsupported negotiated MCP version: {negotiated}")
        known = {"protocolVersion", "serverInfo", "capabilities", "instructions"}
        self.info = McpInfo(negotiated, dict(result.get("serverInfo", {})),
                            dict(result.get("capabilities", {})), str(result.get("instructions", "")),
                            {key: value for key, value in result.items() if key not in known})
        self.notify("notifications/initialized", {})
        return self.info

    def request(self, method: str, params: Mapping[str, Any], *, initialize: bool = True) -> Any:
        if initialize and self.info is None:
            self.initialize()
        with self._condition:
            self._next_id += 1
            request_id = self._next_id
            self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": dict(params)})
            ready = self._condition.wait_for(
                lambda: request_id in self._responses or self.process.poll() is not None,
                timeout=self.timeout_seconds,
            )
            if not ready or request_id not in self._responses:
                raise TimeoutError(f"MCP request timed out: {method}; stderr={''.join(self._stderr)}")
            response = self._responses.pop(request_id)
        if "error" in response:
            raise McpProtocolError(str(response["error"]))
        return response.get("result")

    def notify(self, method: str, params: Mapping[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": dict(params)})

    def list_tools(self, *, all_pages: bool = False):
        return self._list_paginated("tools/list", "tools", all_pages=all_pages)

    def call_tool(self, name: str, arguments: Mapping[str, Any], *, progress_token: str = None):
        params = {"name": name, "arguments": dict(arguments)}
        if progress_token:
            params["_meta"] = {"progressToken": progress_token}
        return self.request("tools/call", params)

    def list_resources(self, *, all_pages: bool = False):
        return self._list_paginated("resources/list", "resources", all_pages=all_pages)

    def list_resource_templates(self, *, all_pages: bool = False):
        return self._list_paginated("resources/templates/list", "resourceTemplates", all_pages=all_pages)

    def read_resource(self, uri: str):
        return self.request("resources/read", {"uri": uri})

    def subscribe_resource(self, uri: str) -> None:
        self.request("resources/subscribe", {"uri": uri})

    def unsubscribe_resource(self, uri: str) -> None:
        self.request("resources/unsubscribe", {"uri": uri})

    def list_prompts(self, *, all_pages: bool = False):
        return self._list_paginated("prompts/list", "prompts", all_pages=all_pages)

    def get_prompt(self, name: str, arguments: Mapping[str, Any]):
        return self.request("prompts/get", {"name": name, "arguments": dict(arguments)})

    def complete(self, reference: Mapping[str, Any], argument: Mapping[str, Any]):
        return self.request("completion/complete", {"ref": dict(reference), "argument": dict(argument)})["completion"]

    def get_task(self, task_id: str):
        return self.request("tasks/get", {"taskId": task_id})["task"]

    def cancel_task(self, task_id: str):
        return self.request("tasks/cancel", {"taskId": task_id})["task"]

    def set_logging_level(self, level: str) -> None:
        self.request("logging/setLevel", {"level": level})

    def cancel_request(self, request_id: Any, *, reason: str = "") -> None:
        params = {"requestId": request_id}
        if reason:
            params["reason"] = reason
        self.notify("notifications/cancelled", params)

    def pop_notifications(self, method: str = None):
        with self._condition:
            selected = []
            retained = []
            while self.notifications:
                item = self.notifications.popleft()
                if method is None or item.get("method") == method:
                    selected.append(item)
                else:
                    retained.append(item)
            self.notifications.extend(retained)
            return tuple(selected)

    def wait_for_notification(self, method: str, *, timeout_seconds: float = None):
        timeout = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        with self._condition:
            ready = self._condition.wait_for(
                lambda: any(item.get("method") == method for item in self.notifications)
                or self.process.poll() is not None,
                timeout=timeout,
            )
            if not ready:
                return None
            selected = None
            retained = []
            while self.notifications:
                item = self.notifications.popleft()
                if selected is None and item.get("method") == method:
                    selected = item
                else:
                    retained.append(item)
            self.notifications.extend(retained)
            return selected

    def _list_paginated(self, method: str, result_key: str, *, all_pages: bool):
        values = []
        cursor = None
        while True:
            params = {"cursor": cursor} if cursor else {}
            result = self.request(method, params)
            values.extend(result.get(result_key, ()))
            cursor = result.get("nextCursor")
            if not all_pages or not cursor:
                return tuple(values)

    def close(self) -> None:
        if self.process.poll() is None:
            self._terminate_process_tree(force=os.name == "nt")
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._terminate_process_tree(force=True)
                self.process.wait(timeout=3)
        if self._owned_process_group_id is not None:
            self._terminate_process_tree(force=True)
            self._owned_process_group_id = None
        self._reader.join(timeout=1)
        self._stderr_reader.join(timeout=1)
        streams = (
            (self.process.stdin, False),
            (self.process.stdout, self._reader.is_alive()),
            (self.process.stderr, self._stderr_reader.is_alive()),
        )
        for stream, reader_alive in streams:
            if stream and not stream.closed and not reader_alive:
                stream.close()

    def _terminate_process_tree(self, *, force: bool) -> None:
        if os.name == "posix":
            process_group = self._owned_process_group_id
            if process_group is not None:
                try:
                    os.killpg(process_group, signal.SIGKILL if force else signal.SIGTERM)
                except ProcessLookupError:
                    pass
                return
        elif os.name == "nt":
            command = ["taskkill", "/PID", str(self.process.pid), "/T"]
            if force:
                command.append("/F")
            completed = subprocess.run(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=False, timeout=3,
            )
            if completed.returncode == 0:
                return
        if force:
            self.process.kill()
        else:
            self.process.terminate()

    def _detect_owned_process_group(self) -> Optional[int]:
        if os.name != "posix":
            return None
        try:
            process_group = os.getpgid(self.process.pid)
        except ProcessLookupError:
            return None
        if process_group == self.process.pid and process_group != os.getpgrp():
            return process_group
        return None

    def _send(self, payload: Mapping[str, Any]) -> None:
        with self._write_lock:
            self.process.stdin.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.process.stdin.flush()

    def _read_loop(self) -> None:
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                with self._condition:
                    self.notifications.append({
                        "method": "protocol/unparsed", "params": {"line": line.rstrip()},
                    })
                    self._condition.notify_all()
                continue
            if "id" in message and "method" not in message:
                with self._condition:
                    self._responses[message["id"]] = message
                    self._condition.notify_all()
            elif "id" in message and "method" in message:
                self._handle_server_request(message)
            elif "method" in message:
                with self._condition:
                    self.notifications.append(message)
                    self._condition.notify_all()
        with self._condition:
            self._condition.notify_all()

    def _handle_server_request(self, message: Mapping[str, Any]) -> None:
        method = message["method"]
        params = message.get("params", {})
        try:
            current_depth = int(getattr(self._server_request_depth, "value", 0))
            declared_depth = int(params.get("depth", params.get("_meta", {}).get("runtimeDepth", 0)) or 0)
            if max(current_depth, declared_depth) >= self.max_server_request_depth:
                raise McpProtocolError(
                    f"MCP server request recursion limit {self.max_server_request_depth} exceeded"
                )
            self._server_request_depth.value = current_depth + 1
            if method == "sampling/createMessage" and self.sampling_handler:
                result = self.sampling_handler(params)
            elif method == "elicitation/create" and self.elicitation_handler:
                result = self.elicitation_handler(params)
                if isinstance(result, Mapping) and result.get("action") == "accept":
                    schema = params.get("requestedSchema")
                    if isinstance(schema, Mapping):
                        validate_structured_output(
                            json.dumps(result.get("content", {}), ensure_ascii=False), schema,
                        )
            elif method == "roots/list" and self.roots_handler:
                result = {"roots": self.roots_handler()}
            else:
                raise McpProtocolError(f"unsupported server request: {method}")
            self._send({"jsonrpc": "2.0", "id": message["id"], "result": result})
        except Exception as exc:
            self._send({"jsonrpc": "2.0", "id": message["id"],
                        "error": {"code": -32603, "message": str(exc)}})
        finally:
            self._server_request_depth.value = max(0, int(getattr(
                self._server_request_depth, "value", 1,
            )) - 1)

    def _stderr_loop(self) -> None:
        for line in self.process.stderr:
            self._stderr.append(line)


class McpSessionSupervisor:
    """Restart a failed stdio peer and replay only explicitly idempotent requests."""

    def __init__(self, command: Sequence[str], *, protocol_versions: Sequence[str],
                 timeout_seconds: float = 30.0, max_reconnect_attempts: int = 2,
                 backoff_seconds: float = 0.1, session_factory=None, **session_options) -> None:
        if max_reconnect_attempts < 0:
            raise ValueError("max_reconnect_attempts cannot be negative")
        self.command = tuple(command)
        self.protocol_versions = tuple(protocol_versions)
        self.timeout_seconds = timeout_seconds
        self.max_reconnect_attempts = max_reconnect_attempts
        self.backoff_seconds = backoff_seconds
        self.session_factory = session_factory or McpSession.stdio
        self.session_options = dict(session_options)
        self._session = None
        self._lock = threading.RLock()

    def request(self, method: str, params: Mapping[str, Any], *, idempotent: bool = False):
        attempts = 0
        while True:
            session = self._current()
            try:
                return session.request(method, params)
            except (BrokenPipeError, ConnectionError, EOFError, TimeoutError, McpProtocolError):
                if not idempotent or attempts >= self.max_reconnect_attempts:
                    raise
                attempts += 1
                self._discard()
                if self.backoff_seconds:
                    time.sleep(self.backoff_seconds * (2 ** (attempts - 1)))

    def close(self) -> None:
        self._discard()

    def _current(self):
        with self._lock:
            if self._session is None:
                self._session = self.session_factory(
                    self.command, protocol_versions=self.protocol_versions,
                    timeout_seconds=self.timeout_seconds, **self.session_options,
                )
                self._session.initialize()
            return self._session

    def _discard(self) -> None:
        with self._lock:
            session, self._session = self._session, None
        if session is not None:
            session.close()
