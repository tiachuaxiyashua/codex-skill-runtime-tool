from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from enum import Enum
from typing import FrozenSet, Iterable, Tuple

from runtime.ir.models import IRObject, WorkflowSpec
from runtime.ir.schema import canonical_hash
from .discovery import MixedCompilation


class ExecutionMode(str, Enum):
    NATIVE = "NATIVE"
    RUNTIME = "RUNTIME"
    DEGRADED = "DEGRADED"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class PlanEntry:
    identity_hash: str
    name: str
    mode: ExecutionMode
    required: Tuple[str, ...]
    missing: Tuple[str, ...]
    optional: Tuple[str, ...] = ()
    missing_required: Tuple[str, ...] = ()
    missing_optional: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ExecutionPlan:
    entries: Tuple[PlanEntry, ...]
    snapshot_hash: str


def plan_components(
    compilation: MixedCompilation,
    *,
    native_capabilities: Iterable[str],
    runtime_capabilities: Iterable[str],
) -> ExecutionPlan:
    native, runtime = frozenset(native_capabilities), frozenset(runtime_capabilities)
    entries = []
    for component in compilation.components:
        required_values, optional_values = _requirements(component)
        required = tuple(sorted(required_values))
        optional = tuple(sorted(optional_values))
        enabled = not component.sources or any(source.enabled for source in component.sources)
        missing_required = tuple(
            item for item in required if item not in native and item not in runtime
        )
        missing_optional = tuple(
            item for item in optional if item not in native and item not in runtime
        )
        missing = (("component.enabled",) if not enabled else ()) + missing_required + missing_optional
        if not enabled:
            mode = ExecutionMode.UNSUPPORTED
        elif missing_required:
            mode = ExecutionMode.UNSUPPORTED
        elif missing_optional:
            mode = ExecutionMode.DEGRADED
        elif required and all(item in native for item in required + optional):
            mode = ExecutionMode.NATIVE
        else:
            mode = ExecutionMode.RUNTIME
        entries.append(PlanEntry(
            canonical_hash(component), component.name, mode, required, missing,
            optional, missing_required, missing_optional,
        ))
    entries = tuple(sorted(entries, key=lambda item: (item.name, item.identity_hash)))
    payload = {
        "components": [canonical_hash(item) for item in compilation.components],
        "reports": [asdict(item) for item in compilation.field_reports],
        "diagnostics": [asdict(item) for item in compilation.diagnostics],
        "format_diagnostics": [asdict(item) for item in compilation.format_diagnostics],
        "source_hashes": compilation.source_hashes,
        "entries": [{**asdict(item), "mode": item.mode.value} for item in entries],
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return ExecutionPlan(entries, digest)


def _requirements(component: IRObject) -> tuple[FrozenSet[str], FrozenSet[str]]:
    required = set()
    optional = set()
    if isinstance(component, WorkflowSpec):
        if component.instructions:
            required.add("workflow.instructions")
        if component.invocation_policy.get("context"):
            required.add("claude.context")
        if component.attributes.get("interface"):
            required.add("codex.interface")
    declared = component.attributes.get("requirements")
    if isinstance(declared, dict):
        required.update(str(item) for item in declared.get("required", ()) if str(item))
        optional.update(str(item) for item in declared.get("optional", ()) if str(item))
    optional.difference_update(required)
    return frozenset(required), frozenset(optional)
