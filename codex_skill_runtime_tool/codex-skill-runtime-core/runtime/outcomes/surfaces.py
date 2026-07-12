"""Consistent legacy and structured projections for execution outcomes."""

from __future__ import annotations

from dataclasses import asdict
from enum import Enum
from typing import Any, Dict

from .model import ExecutionOutcome, OutcomeStatus


def gate_status_for_outcome(outcome: ExecutionOutcome) -> str:
    return {
        OutcomeStatus.SUCCESS: "PASS",
        OutcomeStatus.DEGRADED: "WARN",
        OutcomeStatus.FAILED: "FAIL",
        OutcomeStatus.BLOCKED: "BLOCKED",
        OutcomeStatus.CANCELLED: "CANCELLED",
        OutcomeStatus.RUNNING: "BLOCKED",
    }[outcome.status]


def exit_code_for_outcome(outcome: ExecutionOutcome) -> int:
    return 0 if outcome.status in {OutcomeStatus.SUCCESS, OutcomeStatus.DEGRADED} else 2


def node_status_for_outcome(outcome: ExecutionOutcome) -> str:
    return {
        OutcomeStatus.SUCCESS: "done",
        OutcomeStatus.DEGRADED: "done",
        OutcomeStatus.FAILED: "failed",
        OutcomeStatus.BLOCKED: "blocked",
        OutcomeStatus.CANCELLED: "cancelled",
        OutcomeStatus.RUNNING: "running",
    }[outcome.status]


def _json_value(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def serialize_outcome(outcome: ExecutionOutcome) -> Dict[str, Any]:
    return _json_value(asdict(outcome))
