from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol, Tuple, runtime_checkable


class ToolStatus(str, Enum):
    OK = "OK"
    ERROR = "ERROR"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class ToolContext:
    session_id: str
    workspace: Path
    artifact_root: Path
    cancellation: Any = None


@dataclass(frozen=True)
class ToolArtifact:
    path: Path
    media_type: str
    sha256: str
    size_bytes: int
    provenance: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolResult:
    status: ToolStatus
    output: Mapping[str, Any] = field(default_factory=dict)
    message: str = ""
    artifacts: Tuple[ToolArtifact, ...] = ()
    events: Tuple[Mapping[str, Any], ...] = ()


@runtime_checkable
class ToolProvider(Protocol):
    def list_tools(self) -> Tuple[Mapping[str, Any], ...]: ...
    def health(self) -> Mapping[str, Any]: ...
    def execute(self, name: str, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult: ...
