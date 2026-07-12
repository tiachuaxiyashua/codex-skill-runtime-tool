from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Mapping


PRESERVED_KEYS = {
    "status", "error", "errors", "message", "id", "path", "url", "count", "total",
    "exit_code", "returncode", "artifact", "artifacts", "cursor", "next_cursor",
}


@dataclass(frozen=True)
class CompressionResult:
    value: Any
    compressed: bool
    original_bytes: int
    compressed_bytes: int
    savings_ratio: float
    error: str = ""


class ResultCompressor:
    def __init__(self, *, min_bytes: int = 4096, target_bytes: int = 4096,
                 strategy: Callable[[Any, int], Any] = None) -> None:
        self.min_bytes = min_bytes
        self.target_bytes = target_bytes
        self.strategy = strategy or structural_compress

    def compress(self, value: Any) -> CompressionResult:
        original_bytes = _size(value)
        if original_bytes < self.min_bytes:
            return CompressionResult(value, False, original_bytes, original_bytes, 0.0)
        try:
            candidate = self.strategy(value, self.target_bytes)
            compressed_bytes = _size(candidate)
            if compressed_bytes >= original_bytes:
                return CompressionResult(value, False, original_bytes, original_bytes, 0.0)
            savings = 1.0 - compressed_bytes / original_bytes
            return CompressionResult(candidate, True, original_bytes, compressed_bytes, savings)
        except Exception as exc:
            return CompressionResult(value, False, original_bytes, original_bytes, 0.0,
                                     f"{type(exc).__name__}: {exc}")


def structural_compress(value: Any, target_bytes: int) -> Any:
    return _compress(value, max(256, target_bytes), depth=0)


def _compress(value: Any, budget: int, *, depth: int) -> Any:
    if depth > 8:
        return {"_runtime_truncated": True, "type": type(value).__name__}
    if isinstance(value, Mapping):
        result = {}
        keys = list(value)
        ordered = [key for key in keys if str(key) in PRESERVED_KEYS]
        ordered += [key for key in keys if key not in ordered]
        per_item = max(64, budget // max(1, len(ordered)))
        for key in ordered:
            item = value[key]
            if str(key) in PRESERVED_KEYS:
                result[key] = item
            elif _size(result) < budget:
                result[key] = _compress(item, per_item, depth=depth + 1)
        if len(result) < len(value):
            result["_runtime_omitted_fields"] = len(value) - len(result)
        return result
    if isinstance(value, (list, tuple)):
        if len(value) <= 6:
            return [_compress(item, budget // max(1, len(value)), depth=depth + 1) for item in value]
        return {
            "count": len(value),
            "head": [_compress(item, budget // 6, depth=depth + 1) for item in value[:3]],
            "tail": [_compress(item, budget // 6, depth=depth + 1) for item in value[-3:]],
            "_runtime_truncated": True,
        }
    if isinstance(value, str):
        encoded = value.encode("utf-8")
        if len(encoded) <= budget:
            return value
        half = max(16, budget // 2)
        return encoded[:half].decode("utf-8", errors="ignore") + "\n...\n" + \
            encoded[-half:].decode("utf-8", errors="ignore")
    return value


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                          separators=(",", ":")).encode("utf-8"))
