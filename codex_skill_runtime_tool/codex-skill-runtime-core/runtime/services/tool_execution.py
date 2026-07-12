from __future__ import annotations

from pathlib import Path

from runtime.adapters.tools.base import ToolContext
from runtime.adapters.tools.registry import ToolProviderRegistry
from runtime.adapters.tools.runtime import RuntimeToolProvider
from runtime.services.result_compression import ResultCompressor
from runtime.tool_executor import ToolResult as LegacyToolResult


class RegistryToolExecutor:
    """Keep legacy hooks/transcripts while routing observations through the ToolProvider contract."""

    def __init__(self, executor, *, compressor: ResultCompressor = None, observability=None) -> None:
        self.executor = executor
        self.registry = ToolProviderRegistry(
            result_compressor=compressor or ResultCompressor(), observability=observability,
        )
        self.registry.register("runtime", RuntimeToolProvider(executor, ()))

    def execute(self, action):
        name = str(action.get("tool", action.get("type", "")))
        parameters = action.get("parameters")
        if parameters is None:
            parameters = {key: value for key, value in action.items()
                          if key not in {"tool", "type", "reason", "description", "summary"}}
        context = ToolContext(
            self.executor.session.id,
            Path(self.executor.project_root),
            self.executor.session.path("provider-artifacts"),
        )
        result = self.registry.execute("runtime", name, dict(parameters or {}), context)
        for artifact in result.artifacts:
            self.executor.session.add_artifact(
                artifact.path, type_=artifact.media_type,
                metadata={"sha256": artifact.sha256, "size_bytes": artifact.size_bytes,
                          **dict(artifact.provenance)},
            )
        for event in result.events:
            payload = dict(event)
            event_type = str(payload.pop("type", "tool.provider"))
            self.executor.session.event(event_type, f"Tool provider event for {name}", **payload)
        return LegacyToolResult(name, result.status.value, result.message, dict(result.output))
