from __future__ import annotations

import hashlib
import json
import os
import queue
import struct
import subprocess
import threading
import uuid
import zlib
from pathlib import Path
from typing import Any, Mapping

from runtime.services.workspace_dependencies import WorkspaceDependencyResolver

from .base import ToolArtifact, ToolContext, ToolResult, ToolStatus


class VirtualComputerToolProvider:
    def __init__(self, state_root: Path) -> None:
        self.state_root = Path(state_root)
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.state_path = self.state_root / "desktop.json"

    def list_tools(self):
        return tuple({"name": name, "input_schema": {"type": "object"}}
                     for name in ("create_window", "observe", "click", "type", "screenshot"))

    def health(self):
        return {"status": "ready", "backend": "virtual-reference"}

    def execute(self, name: str, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        if name not in {item["name"] for item in self.list_tools()}:
            return ToolResult(ToolStatus.UNSUPPORTED, message=f"unknown computer tool: {name}")
        state = self._load()
        if name == "create_window":
            window = {"id": f"window-{len(state['windows']) + 1}", "title": str(arguments.get("title", "Window")),
                      "width": int(arguments.get("width", 800)), "height": int(arguments.get("height", 600)),
                      "text": "", "cursor": {"x": 0, "y": 0}}
            state["windows"].append(window)
            state["focused"] = window["id"]
        elif name == "click":
            window = self._focused(state)
            window["cursor"] = {"x": int(arguments["x"]), "y": int(arguments["y"])}
        elif name == "type":
            window = self._focused(state)
            window["text"] += str(arguments.get("text", ""))
        elif name == "screenshot":
            self._save(state)
            artifact = self._screenshot(context.artifact_root, state)
            return ToolResult(ToolStatus.OK, self._observe(state), artifacts=(artifact,),
                              events=({"type": "computer.screenshot", "artifact": str(artifact.path)},))
        self._save(state)
        return ToolResult(ToolStatus.OK, self._observe(state),
                          events=({"type": "computer.action", "action": name, "arguments": dict(arguments)},))

    def _load(self):
        if not self.state_path.exists():
            return {"windows": [], "focused": None}
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _save(self, state):
        self.state_path.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")

    def _focused(self, state):
        for window in state["windows"]:
            if window["id"] == state["focused"]:
                return window
        raise ValueError("no focused window")

    def _observe(self, state):
        focused = next((item for item in state["windows"] if item["id"] == state["focused"]), None)
        return {"windows": state["windows"], "focused_window": focused}

    def _screenshot(self, root: Path, state) -> ToolArtifact:
        root.mkdir(parents=True, exist_ok=True)
        window = self._focused(state)
        width, height = max(1, min(1024, window["width"])), max(1, min(768, window["height"]))
        seed = hashlib.sha256((window["title"] + window["text"]).encode()).digest()
        pixel = bytes((seed[0], seed[1], seed[2], 255))
        raw = b"".join(b"\x00" + pixel * width for _ in range(height))
        png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        png += _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")
        path = root / "computer-screenshot.png"
        path.write_bytes(png)
        return ToolArtifact(path, "image/png", hashlib.sha256(png).hexdigest(), len(png),
                            {"provider": "virtual-computer", "window": window["id"]})


class PlaywrightComputerToolProvider:
    TOOL_NAMES = ("open", "create_window", "observe", "click", "type", "press", "wait", "screenshot")

    def __init__(self, state_root: Path, *, resolver: WorkspaceDependencyResolver = None,
                 timeout_seconds: float = 30.0, headless: bool = True) -> None:
        self.state_root = Path(state_root)
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.timeout_seconds = timeout_seconds
        self.resolver = resolver or WorkspaceDependencyResolver()
        node = self.resolver.resolve("node", minimum_version="18")
        playwright = self.resolver.resolve("playwright", minimum_version="1.40")
        if node.status != "READY" or playwright.status != "READY":
            raise RuntimeError(f"computer backend dependencies unavailable: node={node.status}, "
                               f"playwright={playwright.status}")
        environment = os.environ.copy()
        environment.update({
            "SKILL_RUNTIME_PLAYWRIGHT_CLI": str(playwright.selected.path),
            "SKILL_RUNTIME_COMPUTER_HEADLESS": "1" if headless else "0",
        })
        helper = Path(__file__).with_name("playwright_computer_host.js")
        self.process = subprocess.Popen(
            [str(node.selected.path), str(helper)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=environment,
        )
        self._lock = threading.RLock()
        self._next_id = 0
        self._responses = queue.Queue()
        self._stderr = []
        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self._reader.start()
        self._stderr_reader.start()
        self._health = self._request("health", {})

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.close()

    def list_tools(self):
        return tuple({"name": name, "input_schema": {"type": "object"}} for name in self.TOOL_NAMES)

    def health(self):
        if self.process.poll() is not None:
            return {"status": "failed", "backend": "playwright-chromium", "stderr": "".join(self._stderr)}
        return dict(self._health)

    def execute(self, name: str, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        if name not in self.TOOL_NAMES:
            return ToolResult(ToolStatus.UNSUPPORTED, message=f"unknown computer tool: {name}")
        if context.cancellation is not None and getattr(context.cancellation, "cancelled", False):
            return ToolResult(ToolStatus.CANCELLED, message="computer action cancelled")
        values = dict(arguments)
        artifact_path = None
        if name == "screenshot":
            context.artifact_root.mkdir(parents=True, exist_ok=True)
            artifact_path = context.artifact_root / f"computer-{uuid.uuid4().hex}.png"
            values["path"] = str(artifact_path)
        try:
            output = self._request(name, values)
        except Exception as exc:
            return ToolResult(ToolStatus.ERROR, message=str(exc),
                              events=({"type": "computer.error", "action": name},))
        artifacts = ()
        if artifact_path is not None:
            content = artifact_path.read_bytes()
            artifacts = (ToolArtifact(
                artifact_path,
                "image/png",
                hashlib.sha256(content).hexdigest(),
                len(content),
                {"provider": "playwright-computer", "url": output.get("url", "")},
            ),)
        return ToolResult(
            ToolStatus.OK,
            output,
            artifacts=artifacts,
            events=({"type": "computer.action", "backend": "playwright-chromium", "action": name},),
        )

    def close(self) -> None:
        if self.process.poll() is None:
            try:
                self._request("close", {}, timeout_seconds=5)
            except Exception:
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

    def _request(self, name: str, arguments: Mapping[str, Any], *, timeout_seconds: float = None):
        with self._lock:
            if self.process.poll() is not None:
                raise RuntimeError(f"Playwright computer process exited: {''.join(self._stderr)}")
            self._next_id += 1
            request_id = self._next_id
            self.process.stdin.write(json.dumps({
                "id": request_id, "name": name, "arguments": dict(arguments),
            }, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.process.stdin.flush()
            try:
                response = self._responses.get(timeout=timeout_seconds or self.timeout_seconds)
            except queue.Empty as exc:
                raise TimeoutError(f"Playwright computer action timed out: {name}") from exc
            if response.get("id") != request_id:
                raise RuntimeError(f"Playwright computer response correlation failed: {response!r}")
            if not response.get("ok"):
                raise RuntimeError(str(response.get("error") or "Playwright computer action failed"))
            return dict(response.get("output") or {})

    def _read_stdout(self) -> None:
        for line in self.process.stdout:
            try:
                self._responses.put(json.loads(line))
            except json.JSONDecodeError:
                self._responses.put({"id": None, "ok": False, "error": f"invalid helper output: {line}"})

    def _read_stderr(self) -> None:
        for line in self.process.stderr:
            self._stderr.append(line)


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
