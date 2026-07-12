"""Vendor-neutral execution boundary for faults, idempotency and surface projections."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import replace
from typing import Any, Callable, Mapping, Optional, Sequence, Tuple

from runtime.outcomes.model import ExecutionOutcome, OutcomeStatus
from runtime.outcomes.reducer import outcome_from_exception, transition_outcome
from runtime.outcomes.repository import OutcomeRepository
from runtime.outcomes.repository import deserialize_outcome
from runtime.state.repository import StateRepository
from runtime.outcomes.surfaces import (
    exit_code_for_outcome,
    gate_status_for_outcome,
    node_status_for_outcome,
    serialize_outcome,
)
from runtime.state.database import StateDatabase


class ExecutionCancelled(RuntimeError):
    pass


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason = "cancelled"

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason

    def cancel(self, reason: str = "cancelled") -> None:
        self._reason = reason or "cancelled"
        self._event.set()


class ExecutionBoundary:
    def __init__(self, database: StateDatabase, *, claim_timeout_seconds: float = 30.0) -> None:
        self.repository = OutcomeRepository(database)
        self.claim_timeout_seconds = claim_timeout_seconds
        self._workers = {}
        self._lock = threading.RLock()

    @staticmethod
    def cancellation_token() -> CancellationToken:
        return CancellationToken()

    def execute(self, *, session_id: str, layer: str, idempotency_key: str,
                operation: Callable[[], Any], compensation: Optional[Callable[[], Any]] = None) -> ExecutionOutcome:
        owner, existing = self.repository.claim(session_id, layer, idempotency_key)
        if existing is not None:
            return existing
        if not owner:
            return self.repository.wait(
                session_id, layer, idempotency_key, timeout_seconds=self.claim_timeout_seconds,
            )
        try:
            result = operation()
            outcome = _success_outcome(result)
        except BaseException as error:
            status = OutcomeStatus.CANCELLED if isinstance(error, ExecutionCancelled) else OutcomeStatus.FAILED
            outcome = transition_outcome(
                ExecutionOutcome.running(), status, message=str(error), cause=error,
                metadata={"layer": layer},
            )
            if compensation is not None:
                try:
                    compensation()
                    compensation_status = "SUCCEEDED"
                except BaseException as compensation_error:
                    compensation_status = "FAILED"
                    outcome = replace(
                        outcome,
                        evidence=outcome.evidence + (
                            f"compensation:{type(compensation_error).__name__}:{compensation_error}",
                        ),
                    )
                outcome = replace(
                    outcome,
                    metadata={**dict(outcome.metadata), "compensation_status": compensation_status},
                )
        return self.repository.commit(session_id, layer, idempotency_key, owner, outcome)

    def execute_process(self, *, session_id: str, layer: str, idempotency_key: str,
                        command: Sequence[str], cancellation: Optional[CancellationToken] = None,
                        timeout_seconds: float = 300.0, cwd: Optional[str] = None) -> ExecutionOutcome:
        token = cancellation or CancellationToken()

        def operation() -> Mapping[str, Any]:
            process = _start_process(command, cwd=cwd)
            with self._lock:
                self._workers.setdefault(session_id, {})[process.pid] = process
            started = time.monotonic()
            try:
                while process.poll() is None:
                    if token.cancelled:
                        _terminate_process(process)
                        raise ExecutionCancelled(token.reason)
                    if time.monotonic() - started >= timeout_seconds:
                        _terminate_process(process)
                        raise TimeoutError(f"process timed out after {timeout_seconds:g}s")
                    time.sleep(0.01)
                stdout, stderr = process.communicate()
                if process.returncode:
                    raise RuntimeError(f"process exited {process.returncode}: {(stderr or stdout).strip()}")
                return {"message": "process completed", "metadata": {
                    "returncode": process.returncode, "stdout": stdout, "stderr": stderr,
                }}
            finally:
                if process.poll() is None:
                    _terminate_process(process)
                for stream in (process.stdout, process.stderr):
                    if stream is not None and not stream.closed:
                        stream.close()
                with self._lock:
                    workers = self._workers.get(session_id, {})
                    workers.pop(process.pid, None)
                    if not workers:
                        self._workers.pop(session_id, None)

        return self.execute(
            session_id=session_id, layer=layer, idempotency_key=idempotency_key, operation=operation,
        )

    def active_workers(self, session_id: str) -> Tuple[int, ...]:
        with self._lock:
            return tuple(sorted(
                pid for pid, process in self._workers.get(session_id, {}).items()
                if process.poll() is None
            ))


class OutcomeSurfaceService:
    def __init__(self, database: StateDatabase) -> None:
        self.repository = OutcomeRepository(database)
        self.sessions = StateRepository(database)

    def cli(self, session_id: str) -> Mapping[str, Any]:
        outcome = self._required(session_id)
        return {"outcome": serialize_outcome(outcome), "exit_code": exit_code_for_outcome(outcome)}

    def api(self, session_id: str) -> Mapping[str, Any]:
        outcome = self._required(session_id)
        return {"outcome": serialize_outcome(outcome), "gate": gate_status_for_outcome(outcome)}

    def ui(self, session_id: str) -> Mapping[str, Any]:
        outcome = self._required(session_id)
        return {"outcome": serialize_outcome(outcome), "node_status": node_status_for_outcome(outcome)}

    def _required(self, session_id: str) -> ExecutionOutcome:
        outcome = self.repository.latest(session_id)
        if outcome is None:
            session = self.sessions.get_session(session_id)
            if session is not None and session["outcome"] is not None:
                outcome = deserialize_outcome(session["outcome"])
        if outcome is None:
            raise KeyError(session_id)
        return outcome


def _success_outcome(result: Any) -> ExecutionOutcome:
    if isinstance(result, ExecutionOutcome):
        if not result.status.terminal:
            raise ValueError("operation returned a non-terminal outcome")
        return result
    value = dict(result) if isinstance(result, Mapping) else {}
    return transition_outcome(
        ExecutionOutcome.running(), OutcomeStatus.SUCCESS,
        message=str(value.get("message", "completed")),
        evidence=tuple(value.get("evidence", ())),
        metadata=dict(value.get("metadata", {})),
    )


def _start_process(command: Sequence[str], *, cwd: Optional[str]) -> subprocess.Popen:
    kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True, "cwd": cwd}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(list(command), **kwargs)


def _terminate_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        process.terminate()
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            process.kill()
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                return
        process.wait(timeout=2)
