"""MCP Apps presentation projection independent from tool execution outcome."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class McpAppDocument:
    path: Path
    resource_uri: str


class McpAppReferenceHost:
    """Minimal interactive host for MCP text/html resources and JSON-RPC UI messages."""

    def materialize(self, presentation: Mapping[str, Any], output_root: Path) -> McpAppDocument:
        if presentation.get("status") != "SUPPORTED":
            raise ValueError("interactive MCP App host requires a supported presentation")
        resource = presentation.get("resource") if isinstance(presentation.get("resource"), Mapping) else {}
        contents = resource.get("contents") or ()
        content = next((item for item in contents if item.get("mimeType") == "text/html"), None)
        if content is None or not isinstance(content.get("text"), str):
            raise ValueError("MCP App resource must include text/html content")
        output_root = Path(output_root)
        output_root.mkdir(parents=True, exist_ok=True)
        resource_html = base64.b64encode(content["text"].encode("utf-8")).decode("ascii")
        tool_result = base64.b64encode(json.dumps({
            "jsonrpc": "2.0",
            "method": "ui/notifications/tool-result",
            "params": {
                "messages": list(presentation.get("messages") or ()),
                "artifactRefs": list(presentation.get("artifact_refs") or ()),
                "structuredContent": dict(presentation.get("structured_content") or {}),
            },
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).decode("ascii")
        path = output_root / "index.html"
        path.write_text(_host_document(resource_html, tool_result), encoding="utf-8")
        return McpAppDocument(path, str(resource.get("uri") or ""))


class McpAppsBridge:
    def __init__(self, *, ui_capable: bool) -> None:
        self.ui_capable = ui_capable

    def project(self, session: Any, tool: Mapping[str, Any], result: Mapping[str, Any]):
        metadata = tool.get("_meta") if isinstance(tool.get("_meta"), Mapping) else {}
        resource_uri = metadata.get("ui/resourceUri") or metadata.get("openai/outputTemplate")
        if not resource_uri:
            return ()
        result_meta = result.get("_meta") if isinstance(result.get("_meta"), Mapping) else {}
        messages = result_meta.get("ui/messages") or ()
        artifacts = result.get("artifactRefs") or ()
        event = {
            "type": "mcp.app.presentation",
            "status": "SUPPORTED" if self.ui_capable else "DEGRADED",
            "messages": tuple(messages),
            "artifact_refs": tuple(artifacts),
            "structured_content": dict(result.get("structuredContent") or {}),
            "headless": not self.ui_capable,
        }
        try:
            event["resource"] = self._resource(session, str(resource_uri))
        except Exception as exc:
            event.update({
                "status": "DEGRADED",
                "resource": {"uri": str(resource_uri)},
                "error": f"{type(exc).__name__}: {exc}",
            })
        return (event,)

    @staticmethod
    def _resource(session: Any, uri: str):
        descriptors = tuple(session.list_resources()) if hasattr(session, "list_resources") else ()
        descriptor = next((dict(item) for item in descriptors if item.get("uri") == uri), {"uri": uri})
        if hasattr(session, "read_resource"):
            payload = session.read_resource(uri)
            descriptor["contents"] = tuple(payload.get("contents") or ())
        return descriptor


def _host_document(resource_html: str, tool_result: str) -> str:
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>MCP App Host</title>
<style>
html,body{{margin:0;height:100%;font:14px system-ui,sans-serif;background:#f7f7f7;color:#171717}}
main{{display:grid;grid-template-rows:minmax(240px,1fr) auto;height:100%}}
iframe{{width:100%;height:100%;border:0;background:white}}
output{{display:block;min-height:32px;padding:8px 12px;border-top:1px solid #ccc;white-space:pre-wrap}}
</style></head><body><main>
<iframe id="mcp-app-view" title="MCP App" sandbox="allow-scripts"></iframe>
<output id="mcp-app-host-events" aria-live="polite">waiting for UI message</output>
</main><script>
const decode = value => new TextDecoder().decode(Uint8Array.from(atob(value), c => c.charCodeAt(0)));
const frame = document.querySelector('#mcp-app-view');
const events = document.querySelector('#mcp-app-host-events');
const received = [];
window.addEventListener('message', event => {{
  if (event.source !== frame.contentWindow) return;
  received.push(event.data);
  events.textContent = JSON.stringify(received);
}});
frame.addEventListener('load', () => {{
  frame.contentWindow.postMessage(JSON.parse(decode('{tool_result}')), '*');
}});
frame.srcdoc = decode('{resource_html}');
</script></body></html>"""
