from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Mapping

from .base import ToolArtifact, ToolContext, ToolProvider, ToolResult, ToolStatus


class ToolProviderRegistry:
    def __init__(self, *, result_compressor=None, observability=None) -> None:
        self._providers: Dict[str, ToolProvider] = {}
        self.result_compressor = result_compressor
        self.observability = observability

    def register(self, name: str, provider: ToolProvider) -> None:
        if not name or name in self._providers:
            raise ValueError(f"tool provider already registered or invalid: {name}")
        self._providers[name] = provider

    def unregister(self, name: str) -> None:
        self._providers.pop(name, None)

    def names(self):
        return tuple(sorted(self._providers))

    def tools(self, name: str):
        provider = self._providers.get(name)
        if provider is None:
            raise KeyError(name)
        return tuple(dict(item) for item in provider.list_tools())

    def execute(self, provider_name: str, tool_name: str, arguments: Mapping[str, Any],
                context: ToolContext) -> ToolResult:
        provider = self._providers.get(provider_name)
        if provider is None:
            return ToolResult(ToolStatus.UNSUPPORTED, message=f"unknown tool provider: {provider_name}")
        try:
            health = provider.health()
        except Exception as exc:
            return ToolResult(ToolStatus.ERROR, message=f"tool provider health failed: {type(exc).__name__}: {exc}")
        if health.get("status") not in {"ready", "healthy", "ok"}:
            return ToolResult(ToolStatus.BLOCKED, message=f"tool provider is unhealthy: {provider_name}",
                              output={"health": dict(health)})
        try:
            result = provider.execute(tool_name, arguments, context)
        except Exception as exc:
            return ToolResult(ToolStatus.ERROR, message=f"tool provider failed: {type(exc).__name__}: {exc}")
        result = self._compress_result(provider_name, tool_name, result, context)
        if self.observability is not None:
            trace = self.observability.ensure_trace(context.session_id)
            self.observability.record_span(
                trace.id, parent_span_id=trace.root_span_id, kind="tool",
                name=f"{provider_name}.{tool_name}", status=_trace_status(result.status),
                usage={}, cost={}, attributes={
                    "provider": provider_name, "tool": tool_name,
                    "artifact_count": len(result.artifacts),
                },
            )
        return result

    def _compress_result(self, provider_name: str, tool_name: str, result: ToolResult,
                         context: ToolContext) -> ToolResult:
        if self.result_compressor is None or result.status is not ToolStatus.OK:
            return result
        compressed = self.result_compressor.compress(result.output)
        if not compressed.compressed or not isinstance(compressed.value, Mapping):
            return result
        payload = json.dumps(result.output, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(payload).hexdigest()
        artifact_root = Path(context.artifact_root)
        artifact_root.mkdir(parents=True, exist_ok=True)
        path = artifact_root / f"{provider_name}-{tool_name}-{digest[:12]}.full.json"
        path.write_bytes(payload)
        artifact = ToolArtifact(
            path, "application/json", digest, len(payload),
            {"provider": provider_name, "tool": tool_name, "kind": "uncompressed_tool_result"},
        )
        output = dict(compressed.value)
        output["_runtime_compression"] = {
            "compressed": True,
            "original_bytes": compressed.original_bytes,
            "compressed_bytes": compressed.compressed_bytes,
            "savings_ratio": compressed.savings_ratio,
            "original_artifact": str(path),
            "sha256": digest,
        }
        return ToolResult(result.status, output, result.message, result.artifacts + (artifact,), result.events)


def _trace_status(status):
    return {
        ToolStatus.OK: "SUCCESS", ToolStatus.ERROR: "FAILED",
        ToolStatus.BLOCKED: "BLOCKED", ToolStatus.CANCELLED: "CANCELLED",
        ToolStatus.UNSUPPORTED: "FAILED",
    }[status]
