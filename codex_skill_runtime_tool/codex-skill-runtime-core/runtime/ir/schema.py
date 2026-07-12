"""Strict JSON conversion and canonical hashing for Runtime IR."""

from __future__ import annotations

import hashlib
import json
from dataclasses import fields
from typing import Any, Dict, Mapping, Type

from .models import ComponentSource, IRObject, IR_SCHEMA_VERSION, TYPE_BY_KIND


class IRValidationError(ValueError):
    pass


def _json_value(value: Any, path: str) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, ComponentSource):
        return _json_value(value.to_dict(), path)
    if isinstance(value, Mapping):
        result: Dict[str, Any] = {}
        for key in sorted(value):
            if not isinstance(key, str):
                raise IRValidationError(f"{path}: JSON object key must be a string")
            result[key] = _json_value(value[key], f"{path}.{key}")
        return result
    if isinstance(value, (list, tuple)):
        return [_json_value(item, f"{path}[{index}]") for index, item in enumerate(value)]
    raise IRValidationError(f"{path}: value is not JSON-compatible ({type(value).__name__})")


def to_dict(value: IRObject) -> Dict[str, Any]:
    if value.schema_version != IR_SCHEMA_VERSION:
        raise IRValidationError(f"unsupported schema_version {value.schema_version!r}")
    payload: Dict[str, Any] = {"kind": value.KIND}
    for item in fields(value):
        payload[item.name] = _json_value(getattr(value, item.name), item.name)
    return payload


def from_dict(payload: Mapping[str, Any]) -> IRObject:
    if not isinstance(payload, Mapping):
        raise IRValidationError("Runtime IR document must be an object")
    kind = payload.get("kind")
    model_type: Type[IRObject] | None = TYPE_BY_KIND.get(kind) if isinstance(kind, str) else None
    if model_type is None:
        raise IRValidationError(f"unknown Runtime IR kind {kind!r}")
    expected = {item.name for item in fields(model_type)} | {"kind"}
    unknown = set(payload) - expected
    if unknown:
        raise IRValidationError(f"unknown top-level field(s): {', '.join(sorted(unknown))}")
    if payload.get("schema_version", IR_SCHEMA_VERSION) != IR_SCHEMA_VERSION:
        raise IRValidationError(f"unsupported schema_version {payload.get('schema_version')!r}")
    values = {key: value for key, value in payload.items() if key != "kind"}
    try:
        values["sources"] = tuple(ComponentSource.from_dict(item) for item in values.get("sources", ()))
    except (KeyError, TypeError, ValueError) as exc:
        raise IRValidationError(f"invalid sources: {exc}") from exc
    for item in fields(model_type):
        if item.name in values and isinstance(item.default, tuple) and isinstance(values[item.name], list):
            values[item.name] = tuple(values[item.name])
    try:
        return model_type(**values)
    except (TypeError, ValueError) as exc:
        raise IRValidationError(f"invalid {kind}: {exc}") from exc


def canonical_json(value: IRObject) -> str:
    try:
        return json.dumps(to_dict(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        if isinstance(exc, IRValidationError):
            raise
        raise IRValidationError(f"cannot canonicalize Runtime IR: {exc}") from exc


def canonical_hash(value: IRObject) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
