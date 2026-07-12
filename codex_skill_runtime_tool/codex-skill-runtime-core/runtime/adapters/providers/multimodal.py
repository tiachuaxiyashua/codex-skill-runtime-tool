"""Validation helpers for vendor-neutral provider content references."""

from __future__ import annotations

import base64
from typing import Any, Mapping


DEFAULT_MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024


def attachment_data(block: Mapping[str, Any], *, max_bytes: int) -> str:
    value = str(block.get("data") or "")
    if not value:
        raise ValueError(f"{block.get('type', 'attachment')} attachment requires data, url, or file_id")
    try:
        decoded = base64.b64decode(value.encode("ascii"), validate=True)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("attachment data must be valid base64") from exc
    if len(decoded) > max_bytes:
        raise ValueError(f"attachment exceeds max_attachment_bytes ({len(decoded)} > {max_bytes})")
    return value


def max_attachment_bytes(metadata: Mapping[str, Any]) -> int:
    value = int(metadata.get("max_attachment_bytes", DEFAULT_MAX_ATTACHMENT_BYTES))
    if value <= 0:
        raise ValueError("max_attachment_bytes must be positive")
    return value


def data_url(media_type: str, data: str) -> str:
    if not media_type or "/" not in media_type:
        raise ValueError("attachment media_type is required")
    return f"data:{media_type};base64,{data}"
