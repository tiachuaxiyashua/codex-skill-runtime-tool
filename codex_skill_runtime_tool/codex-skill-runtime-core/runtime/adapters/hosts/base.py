from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, FrozenSet, Mapping, Optional, Tuple


class HostCapabilityError(RuntimeError):
    pass


@dataclass(frozen=True)
class HostCapabilities:
    name: str
    version: str
    capabilities: FrozenSet[str]


@dataclass(frozen=True)
class HostSession:
    host: str
    native_session_id: str
    model: Optional[str] = None
    provider: Optional[str] = None
    native_response_id: Optional[str] = None
    parent_native_session_id: Optional[str] = None
    configuration: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HostTurnRequest:
    text: str
    structured_output: Optional[Mapping[str, Any]] = None
    attachments: Tuple[Mapping[str, Any], ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HostTurnResult:
    session: HostSession
    native_turn_id: str
    status: str
    text: str = ""
    usage: Mapping[str, Any] = field(default_factory=dict)
    events: Tuple[Mapping[str, Any], ...] = ()
    request_bytes: int = 0


def require_capability(capabilities: HostCapabilities, name: str) -> None:
    if name not in capabilities.capabilities:
        raise HostCapabilityError(f"host {capabilities.name} does not support {name}")
