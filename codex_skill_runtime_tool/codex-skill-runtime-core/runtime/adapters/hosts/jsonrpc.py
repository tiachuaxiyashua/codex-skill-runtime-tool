from __future__ import annotations

import json
import queue
import subprocess
import threading
from typing import Any, Iterable, Mapping, Optional, Sequence, Tuple


class JsonRpcError(RuntimeError):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


class LineJsonRpcClient:
    def __init__(self, command: Sequence[str], *, timeout_seconds: float = 30.0,
                 cwd: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> None:
        self.command = tuple(command)
        self.timeout_seconds = timeout_seconds
        self.process = subprocess.Popen(
            list(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, cwd=cwd, env=dict(env) if env is not None else None,
        )
        self._lock = threading.RLock()
        self._next_id = 0
        self._responses = {}
        self._response_condition = threading.Condition(self._lock)
        self._notifications = queue.Queue()
        self._deferred_notifications = []
        self._stderr = []
        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self._reader.start()
        self._stderr_reader.start()

    def request(self, method: str, params: Mapping[str, Any]) -> Any:
        with self._response_condition:
            if self.process.poll() is not None:
                raise RuntimeError(f"JSON-RPC process exited: {self.stderr_text}")
            self._next_id += 1
            request_id = self._next_id
            payload = {"id": request_id, "method": method, "params": dict(params)}
            self.process.stdin.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.process.stdin.flush()
            ready = self._response_condition.wait_for(
                lambda: request_id in self._responses or self.process.poll() is not None,
                timeout=self.timeout_seconds,
            )
            if not ready or request_id not in self._responses:
                raise TimeoutError(f"JSON-RPC request timed out: {method}; stderr={self.stderr_text}")
            response = self._responses.pop(request_id)
        if "error" in response:
            error = response["error"]
            raise JsonRpcError(int(error.get("code", -32000)), str(error.get("message", "JSON-RPC error")),
                               error.get("data"))
        return response.get("result")

    def drain_notifications(self, predicate=None) -> Tuple[Mapping[str, Any], ...]:
        values = list(self._deferred_notifications)
        self._deferred_notifications.clear()
        while True:
            try:
                values.append(self._notifications.get_nowait())
            except queue.Empty:
                break
        if predicate is None:
            return tuple(values)
        matched = []
        for value in values:
            if predicate(value):
                matched.append(value)
            else:
                self._deferred_notifications.append(value)
        return tuple(matched)

    def wait_notification(self, method: str, *, timeout_seconds: Optional[float] = None,
                          predicate=None) -> Mapping[str, Any]:
        for index, value in enumerate(tuple(self._deferred_notifications)):
            if value.get("method") == method and (predicate is None or predicate(value)):
                return self._deferred_notifications.pop(index)
        deadline = __import__("time").monotonic() + (timeout_seconds or self.timeout_seconds)
        while True:
            remaining = deadline - __import__("time").monotonic()
            if remaining <= 0:
                raise TimeoutError(f"JSON-RPC notification timed out: {method}; stderr={self.stderr_text}")
            try:
                value = self._notifications.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError(f"JSON-RPC notification timed out: {method}; stderr={self.stderr_text}") from exc
            if value.get("method") == method and (predicate is None or predicate(value)):
                return value
            self._deferred_notifications.append(value)

    @property
    def stderr_text(self) -> str:
        return "".join(self._stderr)

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream and not stream.closed:
                stream.close()
        self._reader.join(timeout=1)
        self._stderr_reader.join(timeout=1)

    def __enter__(self) -> "LineJsonRpcClient":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def _read_stdout(self) -> None:
        for line in self.process.stdout:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                self._notifications.put({"method": "protocol/unparsed", "params": {"line": line.rstrip()}})
                continue
            if "id" in payload:
                with self._response_condition:
                    self._responses[payload["id"]] = payload
                    self._response_condition.notify_all()
            else:
                self._notifications.put(payload)
        with self._response_condition:
            self._response_condition.notify_all()

    def _read_stderr(self) -> None:
        for line in self.process.stderr:
            self._stderr.append(line)
