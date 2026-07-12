from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable, Tuple

from runtime.adapters.formats.base import FieldReport, FormatCompilation, FormatDiagnostic
from runtime.ir.merge import MergeDiagnostic, merge_components
from runtime.ir.models import IRObject
from runtime.ir.schema import canonical_json


@dataclass(frozen=True)
class MixedCompilation:
    components: Tuple[IRObject, ...]
    field_reports: Tuple[FieldReport, ...]
    diagnostics: Tuple[MergeDiagnostic, ...]
    source_hashes: Tuple[str, ...]
    format_diagnostics: Tuple[FormatDiagnostic, ...] = ()


class MixedComponentCompiler:
    def compile(self, compilations: Iterable[FormatCompilation]) -> MixedCompilation:
        values = tuple(compilations)
        groups = {}
        for compilation in values:
            for component in compilation.components:
                logical = (component.KIND, component.name.strip().lower())
                universal = replace(component, namespace="universal")
                groups.setdefault(logical, {})[canonical_json(universal)] = universal
        components, diagnostics = [], []
        for logical in sorted(groups):
            declarations = tuple(groups[logical][key] for key in sorted(groups[logical]))
            if len(declarations) == 1:
                components.append(declarations[0])
                continue
            merged = merge_components(declarations)
            diagnostics.extend(merged.diagnostics)
            if merged.component is not None:
                components.append(merged.component)
        reports = tuple(sorted((item for value in values for item in value.field_reports),
                               key=lambda item: (item.source, item.field, item.status, item.version)))
        return MixedCompilation(
            tuple(sorted(components, key=lambda item: (item.KIND, item.namespace, item.name))),
            reports,
            tuple(sorted(diagnostics, key=lambda item: (item.identity, item.path, item.code))),
            tuple(sorted(value.source_snapshot_hash for value in values)),
            tuple(sorted((item for value in values for item in value.diagnostics),
                         key=lambda item: (item.code, item.source, item.message))),
        )
