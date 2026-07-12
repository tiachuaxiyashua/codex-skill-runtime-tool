"""Versioned model capability catalog and preflight negotiation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Dict, Iterable, Tuple

from runtime.adapters.providers.base import (
    NegotiatedRequest,
    ProviderCapabilities,
    ProviderRequest,
    negotiate_request,
)


@dataclass(frozen=True)
class ModelCapabilityRecord:
    provider: str
    model: str
    capabilities: Tuple[str, ...]
    context_tokens: int
    modalities: Tuple[str, ...]


@dataclass(frozen=True)
class ModelCatalogSnapshot:
    version: str
    models: Tuple[ModelCapabilityRecord, ...]
    snapshot_hash: str


class ModelCapabilityCatalog:
    def __init__(self, *, version: str) -> None:
        if not version.strip():
            raise ValueError("model catalog version is required")
        self.version = version.strip()
        self._records: Dict[Tuple[str, str], ModelCapabilityRecord] = {}

    def register(self, provider: str, model: str, *, capabilities: Iterable[str],
                 context_tokens: int = 0, modalities: Iterable[str] = ("text",)) -> None:
        key = (provider.strip(), model.strip())
        if not all(key):
            raise ValueError("provider and model are required")
        if key in self._records:
            raise ValueError(f"model capability already registered: {provider}/{model}")
        self._records[key] = ModelCapabilityRecord(
            key[0], key[1], tuple(sorted(set(capabilities))), int(context_tokens),
            tuple(sorted(set(modalities))),
        )

    def snapshot(self) -> ModelCatalogSnapshot:
        records = tuple(sorted(self._records.values(), key=lambda item: (item.provider, item.model)))
        payload = {"version": self.version, "models": [item.__dict__ for item in records]}
        digest = hashlib.sha256(json.dumps(
            payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")).hexdigest()
        return ModelCatalogSnapshot(self.version, records, digest)

    def negotiate(self, provider: str, request: ProviderRequest) -> NegotiatedRequest:
        try:
            record = self._records[(provider, request.model)]
        except KeyError as exc:
            raise KeyError(f"unknown model capability: {provider}/{request.model}") from exc
        return negotiate_request(request, ProviderCapabilities(
            request.model, frozenset(record.capabilities), record.context_tokens,
            frozenset(record.modalities), {"catalog_version": self.version},
        ))
