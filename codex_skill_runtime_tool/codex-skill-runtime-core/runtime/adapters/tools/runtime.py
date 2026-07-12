from __future__ import annotations

from typing import Any, Iterable, Mapping

from .base import ToolContext, ToolResult, ToolStatus


class RuntimeToolProvider:
    """Expose the legacy ToolExecutor through the stable provider contract."""

    def __init__(self, executor: Any, tools: Iterable[Mapping[str, Any]]) -> None:
        self.executor = executor
        self._tools = tuple(dict(tool) for tool in tools)

    def list_tools(self):
        return self._tools

    def health(self):
        return {"status": "ready", "backend": "runtime-tool-executor"}

    def execute(self, name: str, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        known = {str(tool.get("name", "")) for tool in self._tools}
        if known and name not in known:
            return ToolResult(ToolStatus.UNSUPPORTED, message=f"unknown runtime tool: {name}")
        try:
            result = self.executor.execute({"tool": name, "parameters": dict(arguments)})
        except Exception as exc:
            return ToolResult(ToolStatus.ERROR, message=f"{type(exc).__name__}: {exc}")
        status = _status(result.status)
        return ToolResult(status, dict(result.data or {}), str(result.summary or ""),
                          events=({"type": "runtime.tool", "tool": name, "status": status.value},))


def _status(value: Any) -> ToolStatus:
    try:
        return ToolStatus(str(value))
    except ValueError:
        return ToolStatus.ERROR
