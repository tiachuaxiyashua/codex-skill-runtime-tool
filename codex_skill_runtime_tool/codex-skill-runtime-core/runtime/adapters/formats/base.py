from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional, Tuple

from runtime.ir.models import IRObject


@dataclass(frozen=True)
class FieldReport:
    source: str
    field: str
    status: str
    version: str
    reason: str
    stability: str = "OBSERVED"


@dataclass(frozen=True)
class FormatDiagnostic:
    code: str
    source: str
    message: str


@dataclass(frozen=True)
class FormatCompilation:
    components: Tuple[IRObject, ...]
    field_reports: Tuple[FieldReport, ...]
    diagnostics: Tuple[FormatDiagnostic, ...] = ()
    source_snapshot_hash: str = ""
    unreported_fields: Tuple[str, ...] = ()


def bind_input_source(
    compilation: FormatCompilation,
    *,
    scope: Optional[str] = None,
    priority: Optional[int] = None,
    enabled: Optional[bool] = None,
) -> FormatCompilation:
    """Apply discovery-scope metadata without changing parsed component content."""
    components = []
    for component in compilation.components:
        sources = tuple(
            replace(
                source,
                scope=scope if scope is not None else source.scope,
                priority=priority if priority is not None else source.priority,
                enabled=enabled if enabled is not None else source.enabled,
            )
            for source in component.sources
        )
        components.append(replace(component, sources=sources))
    return replace(compilation, components=tuple(components))


def complete_field_inventory(
    reports: Tuple[FieldReport, ...],
    *,
    vendor: str,
    version: str,
    inventory: Mapping[str, str],
) -> Tuple[FieldReport, ...]:
    covered = {item.field for item in reports}
    additions = [
        FieldReport("<version-inventory>", field, "UNSUPPORTED", version,
                    "known field was not observed in this compilation", stability)
        for field, stability in sorted(inventory.items()) if field not in covered
    ]
    return tuple(reports) + tuple(additions)


def snapshot_hash(files: Mapping[str, bytes]) -> str:
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(files[name])
        digest.update(b"\0")
    return digest.hexdigest()


class FieldTracker:
    def __init__(self, vendor: str, version: str, source: str, known: Mapping[str, str]) -> None:
        self.vendor = vendor
        self.version = version
        self.source = source
        self.known = dict(known)
        self.reports = []

    def consume(self, values: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        supported, unknown = {}, {}
        for field, value in values.items():
            status = self.known.get(field, "UNSUPPORTED")
            self.reports.append(FieldReport(
                self.source, str(field), status, self.version,
                "compiled into Runtime IR" if status == "SUPPORTED" else (
                    "preserved for later runtime execution" if status == "DEGRADED" else "preserved as unknown vendor extension"
                ),
            ))
            (supported if field in self.known else unknown)[str(field)] = value
        return supported, unknown
