from __future__ import annotations

from typing import Any, Mapping

from ..base import ToolContext, ToolResult, ToolStatus


class McpToolProvider:
    def __init__(self, session: Any, *, apps=None) -> None:
        self.session = session
        self.apps = apps

    def list_tools(self):
        return tuple(self.session.list_tools())

    def health(self):
        process = getattr(self.session, "process", None)
        alive = process is None or process.poll() is None
        return {"status": "ready" if alive else "unhealthy", "backend": "mcp"}

    def execute(self, name: str, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        tools = {str(tool.get("name", "")): tool for tool in self.list_tools()}
        if name not in tools:
            return ToolResult(ToolStatus.UNSUPPORTED, message=f"unknown MCP tool: {name}")
        try:
            value = self.session.call_tool(name, dict(arguments), progress_token=context.session_id)
        except TypeError:
            value = self.session.call_tool(name, dict(arguments))
        except Exception as exc:
            return ToolResult(ToolStatus.ERROR, message=f"{type(exc).__name__}: {exc}")
        status = ToolStatus.ERROR if value.get("isError") else ToolStatus.OK
        events = ({"type": "mcp.tool", "tool": name},)
        if self.apps is not None and status is ToolStatus.OK:
            events += tuple(self.apps.project(self.session, tools[name], value))
        return ToolResult(status, dict(value), events=events)
