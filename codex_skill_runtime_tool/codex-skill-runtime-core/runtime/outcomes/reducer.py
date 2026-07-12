"""Fail-closed outcome transitions and tool-observation reduction."""

from __future__ import annotations

from dataclasses import replace
from typing import Iterable, Optional

from .model import ExecutionOutcome, OutcomeStatus, OutcomeTransitionError, ToolObservation


def transition_outcome(
    outcome: ExecutionOutcome,
    status: OutcomeStatus,
    *,
    message: str = "",
    cause: Optional[BaseException] = None,
    **changes,
) -> ExecutionOutcome:
    if outcome.status is not OutcomeStatus.RUNNING:
        raise OutcomeTransitionError(f"terminal outcome {outcome.status.value} cannot transition")
    if status is OutcomeStatus.RUNNING:
        raise OutcomeTransitionError("transition target must be terminal")
    return replace(
        outcome,
        status=status,
        message=message or outcome.message,
        cause_type=type(cause).__name__ if cause is not None else outcome.cause_type,
        cause_message=str(cause) if cause is not None else outcome.cause_message,
        **changes,
    )


def reduce_final_outcome(
    observations: Iterable[ToolObservation],
    *,
    claimed_final: str,
) -> ExecutionOutcome:
    records = tuple(observations)
    recovered_keys = {
        record.recovery_key
        for record in records
        if record.status.upper() == "OK" and record.recovers and record.recovery_key
    }
    recovered_steps = tuple(
        record.step_id
        for record in records
        if record.status.upper() != "OK" and record.recovery_key in recovered_keys
    )
    active_failures = tuple(
        record
        for record in records
        if record.status.upper() != "OK" and record.step_id not in recovered_steps
    )
    required = tuple(record for record in active_failures if record.required)
    optional = tuple(record for record in active_failures if not record.required)
    evidence = tuple(dict.fromkeys(item for record in records for item in record.evidence))
    base = ExecutionOutcome.running()

    if required:
        first = required[0]
        raw = first.status.upper()
        status = OutcomeStatus.BLOCKED if raw == "BLOCKED" else (
            OutcomeStatus.CANCELLED if raw == "CANCELLED" else OutcomeStatus.FAILED
        )
        return transition_outcome(
            base,
            status,
            message=f"Required tool {first.tool} returned {raw}: {first.summary}".rstrip(": "),
            observations=records,
            failed_step_ids=tuple(record.step_id for record in required),
            recovered_step_ids=recovered_steps,
            evidence=evidence,
        )
    if optional:
        first = optional[0]
        return transition_outcome(
            base,
            OutcomeStatus.DEGRADED,
            message=claimed_final or f"Optional tool {first.tool} returned {first.status.upper()}",
            observations=records,
            failed_step_ids=tuple(record.step_id for record in optional),
            recovered_step_ids=recovered_steps,
            evidence=evidence,
        )
    return transition_outcome(
        base,
        OutcomeStatus.SUCCESS,
        message=claimed_final,
        observations=records,
        recovered_step_ids=recovered_steps,
        evidence=evidence,
    )


def outcome_from_exception(error: BaseException, *, message: str = "") -> ExecutionOutcome:
    return transition_outcome(
        ExecutionOutcome.running(),
        OutcomeStatus.FAILED,
        message=message or str(error),
        cause=error,
    )
