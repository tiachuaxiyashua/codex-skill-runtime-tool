"""Immutable execution outcome and observation records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Optional, Tuple


class OutcomeStatus(str, Enum):
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"
    DEGRADED = "DEGRADED"

    @property
    def terminal(self) -> bool:
        return self is not OutcomeStatus.RUNNING


class OutcomeTransitionError(ValueError):
    pass


@dataclass(frozen=True)
class ToolObservation:
    step_id: str
    tool: str
    status: str
    required: bool = True
    recovery_key: str = ""
    recovers: bool = False
    summary: str = ""
    evidence: Tuple[str, ...] = ()
    data: Mapping[str, Any] = None

    def __post_init__(self) -> None:
        if self.data is None:
            object.__setattr__(self, "data", {})


@dataclass(frozen=True)
class ExecutionOutcome:
    status: OutcomeStatus
    message: str = ""
    observations: Tuple[ToolObservation, ...] = ()
    failed_step_ids: Tuple[str, ...] = ()
    recovered_step_ids: Tuple[str, ...] = ()
    evidence: Tuple[str, ...] = ()
    cause_type: Optional[str] = None
    cause_message: Optional[str] = None
    metadata: Mapping[str, Any] = None

    def __post_init__(self) -> None:
        if self.metadata is None:
            object.__setattr__(self, "metadata", {})

    @classmethod
    def running(cls, *, message: str = "", metadata: Optional[Mapping[str, Any]] = None) -> "ExecutionOutcome":
        return cls(OutcomeStatus.RUNNING, message=message, metadata=dict(metadata or {}))
