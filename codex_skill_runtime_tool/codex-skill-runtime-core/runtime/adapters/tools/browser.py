from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Mapping

from runtime.web_browser import LightweightBrowser

from .base import ToolArtifact, ToolContext, ToolResult, ToolStatus


class BrowserToolProvider:
    def __init__(self, session_dir: Path) -> None:
        self.browser = LightweightBrowser(Path(session_dir))

    def list_tools(self):
        return (
            {"name": "open", "input_schema": {"type": "object", "required": ["url"]}},
            {"name": "click", "input_schema": {"type": "object"}},
            {"name": "find", "input_schema": {"type": "object", "required": ["pattern"]}},
            {"name": "observe", "input_schema": {"type": "object"}},
        )

    def health(self):
        return {"status": "ready", "backend": "lightweight-http"}

    def execute(self, name: str, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        try:
            if name == "open":
                page = self.browser.open(str(arguments["url"]))
            elif name == "click":
                page = self.browser.click(arguments.get("index"), text=str(arguments.get("text", "")),
                                          href=str(arguments.get("href", "")))
            elif name == "find":
                return ToolResult(ToolStatus.OK, {"matches": self.browser.find(str(arguments["pattern"]))})
            elif name == "observe":
                page = self.browser.current()
            else:
                return ToolResult(ToolStatus.UNSUPPORTED, message=f"unknown browser tool: {name}")
            artifact = _json_artifact(context.artifact_root, f"browser-{name}.json", asdict(page),
                                      {"provider": "browser", "action": name})
            return ToolResult(ToolStatus.OK, asdict(page), artifacts=(artifact,),
                              events=({"type": "browser.action", "action": name, "url": page.url},))
        except Exception as exc:
            return ToolResult(ToolStatus.ERROR, message=f"{type(exc).__name__}: {exc}")


def _json_artifact(root: Path, name: str, value: Mapping[str, Any], provenance) -> ToolArtifact:
    root.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    path = root / name
    path.write_bytes(data)
    return ToolArtifact(path, "application/json", hashlib.sha256(data).hexdigest(), len(data), provenance)
