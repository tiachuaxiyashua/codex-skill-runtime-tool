"""Content-addressed large results with stable paging and structured search."""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Tuple

from runtime.state.blobs import BlobStore
from runtime.state.database import StateDatabase


@dataclass(frozen=True)
class LargeResultReference:
    id: str
    digest: str
    media_type: str
    original_bytes: int
    item_count: int

    def to_context(self) -> str:
        return json.dumps({
            "large_result_id": self.id, "sha256": self.digest,
            "media_type": self.media_type, "original_bytes": self.original_bytes,
            "item_count": self.item_count,
            "tools": ["large_result_page", "large_result_search"],
        }, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class ResultPage:
    items: Tuple[Any, ...]
    offset: int
    next_cursor: str
    total: int


class LargeResultStore:
    def __init__(self, state_root, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()
        self.blobs = BlobStore(state_root, database)

    def put(self, value: Any, *, media_type: str) -> LargeResultReference:
        payload = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str,
        ).encode("utf-8")
        blob = self.blobs.put(payload, media_type=media_type)
        result_id = uuid.uuid4().hex
        count = len(value) if isinstance(value, (list, tuple, dict)) else 1
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO large_results_v12 VALUES(?,?,?,?,?,?)",
                (result_id, blob.digest, media_type, len(payload), count, _now()),
            )
        return LargeResultReference(result_id, blob.digest, media_type, len(payload), count)

    def get(self, result_id: str) -> LargeResultReference:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM large_results_v12 WHERE id=?", (result_id,),
            ).fetchone()
        if row is None:
            raise KeyError(result_id)
        self.blobs.get(str(row["digest"]))
        return LargeResultReference(
            str(row["id"]), str(row["digest"]), str(row["media_type"]),
            int(row["original_bytes"]), int(row["item_count"] or 0),
        )

    def page(self, result_id: str, *, offset: int = 0, cursor: str = "",
             limit: int = 100) -> ResultPage:
        if cursor:
            offset = _decode_cursor(cursor, result_id)
        if offset < 0 or limit < 1 or limit > 1000:
            raise ValueError("valid offset and limit 1..1000 are required")
        value = self._value(result_id)
        if isinstance(value, Mapping):
            values = tuple({"key": key, "value": value[key]} for key in sorted(value))
        elif isinstance(value, (list, tuple)):
            values = tuple(value)
        else:
            values = (value,)
        end = min(len(values), offset + limit)
        next_cursor = _encode_cursor(result_id, end) if end < len(values) else ""
        return ResultPage(values[offset:end], offset, next_cursor, len(values))

    def search(self, result_id: str, query: str, *, limit: int = 100) -> Tuple[Mapping[str, Any], ...]:
        if not query or limit < 1 or limit > 1000:
            raise ValueError("query and limit 1..1000 are required")
        needle = query.casefold()
        matches = []
        value = self._value(result_id)
        if isinstance(value, list):
            candidates = ((f"$[{index}]", item) for index, item in enumerate(value))
        elif isinstance(value, Mapping):
            candidates = ((f"$.{key}", value[key]) for key in sorted(value))
        else:
            candidates = (("$", value),)
        for path, item in candidates:
            haystack = json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
            if needle in haystack.casefold():
                matches.append({"path": path, "value": item})
                if len(matches) >= limit:
                    break
        return tuple(matches)

    def _value(self, result_id: str) -> Any:
        reference = self.get(result_id)
        return json.loads(self.blobs.get(reference.digest))


def _walk(value: Any, path: str = "$"):
    if isinstance(value, Mapping):
        for key in sorted(value):
            yield from _walk(value[key], f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk(item, f"{path}[{index}]")
    else:
        yield path, value


def _encode_cursor(result_id: str, offset: int) -> str:
    return base64.urlsafe_b64encode(f"{result_id}:{offset}".encode()).decode().rstrip("=")


def _decode_cursor(cursor: str, result_id: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        encoded_id, raw_offset = raw.rsplit(":", 1)
        if encoded_id != result_id:
            raise ValueError("cursor belongs to another result")
        return int(raw_offset)
    except Exception as exc:
        raise ValueError("invalid large result cursor") from exc


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
