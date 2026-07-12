"""Progressive-disclosure catalog for skills, tools and resources."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Tuple


class ContextSelectionError(KeyError):
    pass


@dataclass(frozen=True)
class ContextEntry:
    id: str
    kind: str
    summary: str
    body: str


@dataclass(frozen=True)
class SelectedContext:
    text: str
    selected_ids: Tuple[str, ...]


class ContextCatalog:
    def __init__(self) -> None:
        self._entries: Dict[str, ContextEntry] = {}

    def register(self, entry_id: str, *, kind: str, summary: str, body: str) -> None:
        if not entry_id or not kind or not summary or entry_id in self._entries:
            raise ValueError(f"invalid or duplicate context entry: {entry_id!r}")
        self._entries[entry_id] = ContextEntry(entry_id, kind, summary, body)

    def discovery(self) -> str:
        return "\n".join(
            f"- `{entry.id}` kind={entry.kind}: {entry.summary}"
            for entry in sorted(self._entries.values(), key=lambda item: item.id)
        )

    def select(self, entry_ids: Iterable[str]) -> SelectedContext:
        ids = tuple(dict.fromkeys(str(item) for item in entry_ids))
        missing = tuple(item for item in ids if item not in self._entries)
        if missing:
            raise ContextSelectionError(f"unknown context entries: {', '.join(missing)}")
        blocks = []
        for entry_id in ids:
            entry = self._entries[entry_id]
            blocks.append(f"[{entry.kind}:{entry.id}]\n{entry.body}")
        return SelectedContext("\n\n".join(blocks), ids)
