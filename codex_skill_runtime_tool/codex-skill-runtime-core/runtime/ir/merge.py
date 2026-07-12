"""Deterministic merge for declarations sharing one canonical identity."""

from __future__ import annotations

import json
import re
from dataclasses import MISSING, dataclass, fields, replace
from typing import Any, Iterable, Mapping, Optional, Sequence, Tuple

from .models import ComponentSource, IRObject


def _slug(value: str, default: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return normalized or default


def canonical_identity(kind: str, namespace: str, name: str) -> str:
    return f"{_slug(kind, 'object')}:{_slug(namespace, 'default')}:{_slug(name, 'unnamed')}"


def component_identity(value: IRObject) -> str:
    return canonical_identity(value.KIND, value.namespace, value.name)


def _source_key(value: ComponentSource) -> Tuple[Any, ...]:
    return (-value.priority, value.format, value.file, value.scope, value.version, not value.enabled,
            json.dumps(value.extensions, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _source_label(value: ComponentSource) -> str:
    return f"{value.format}:{value.file}:{value.scope}@{value.version}"


@dataclass(frozen=True)
class MergeDiagnostic:
    code: str
    identity: str
    path: str
    message: str
    values: Tuple[Any, ...] = ()
    sources: Tuple[str, ...] = ()


@dataclass(frozen=True)
class MergeResult:
    component: Optional[IRObject]
    diagnostics: Tuple[MergeDiagnostic, ...] = ()

    @property
    def ok(self) -> bool:
        return self.component is not None and not self.diagnostics


def _canonical_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _merge_values(values: Sequence[Any], path: str, identity: str, sources: Tuple[str, ...], diagnostics: list) -> Any:
    present = [value for value in values if value is not None]
    if not present:
        return None
    if all(isinstance(value, Mapping) for value in present):
        keys = sorted({key for value in present for key in value})
        return {key: _merge_values([value.get(key) for value in present], f"{path}.{key}" if path else key,
                                   identity, sources, diagnostics) for key in keys}
    if all(isinstance(value, (list, tuple)) for value in present):
        unique = {_canonical_key(item): item for value in present for item in value}
        return [unique[key] for key in sorted(unique)]
    unique = {_canonical_key(value): value for value in present}
    if len(unique) == 1:
        return unique[sorted(unique)[0]]
    ordered = tuple(unique[key] for key in sorted(unique))
    diagnostics.append(MergeDiagnostic(
        code="CONFLICT",
        identity=identity,
        path=path,
        message=f"conflicting scalar values at {path}",
        values=ordered,
        sources=sources,
    ))
    return None


def _field_default(model_field: Any) -> Any:
    if model_field.default is not MISSING:
        return model_field.default
    if model_field.default_factory is not MISSING:
        return model_field.default_factory()
    return MISSING


def merge_components(declarations: Iterable[IRObject]) -> MergeResult:
    items = tuple(declarations)
    if not items:
        return MergeResult(None, (MergeDiagnostic("EMPTY", "", "", "no declarations supplied"),))
    identities = sorted({component_identity(item) for item in items})
    if len(identities) != 1:
        return MergeResult(None, (MergeDiagnostic(
            "IDENTITY_MISMATCH", "|".join(identities), "identity", "declarations have different identities",
            values=tuple(identities),
        ),))
    types = {type(item) for item in items}
    if len(types) != 1:
        return MergeResult(None, (MergeDiagnostic(
            "TYPE_MISMATCH", identities[0], "kind", "declarations use different Runtime IR types",
            values=tuple(sorted(item.__name__ for item in types)),
        ),))
    unique_sources = {_source_key(source): source for item in items for source in item.sources}
    all_sources = tuple(unique_sources[key] for key in sorted(unique_sources))
    source_labels = tuple(_source_label(item) for item in all_sources)
    diagnostics: list[MergeDiagnostic] = []
    model_fields = list(fields(items[0]))
    merged = {}
    for model_field in model_fields:
        name = model_field.name
        if name == "sources":
            merged[name] = all_sources
        else:
            values = [getattr(item, name) for item in items]
            default = _field_default(model_field)
            if default is not MISSING and any(value != default for value in values):
                values = [value for value in values if value != default]
            value = _merge_values(values, name, identities[0], source_labels, diagnostics)
            if isinstance(default, tuple) and isinstance(value, list):
                value = tuple(value)
            merged[name] = value
    if diagnostics:
        ordered = tuple(sorted(diagnostics, key=lambda item: (item.code, item.path, repr(item.values))))
        return MergeResult(None, ordered)
    return MergeResult(replace(items[0], **merged))
