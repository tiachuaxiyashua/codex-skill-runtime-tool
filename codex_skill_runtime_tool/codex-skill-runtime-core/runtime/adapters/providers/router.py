"""Capability-preserving provider selection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Iterable, Tuple

from .base import CapabilityMismatch, ProviderRequest


@dataclass(frozen=True)
class ProviderCandidate:
    name: str
    capabilities: FrozenSet[str]
    cost: float
    latency_ms: float
    available: bool = True


@dataclass(frozen=True)
class ProviderSelection:
    name: str
    degraded_capabilities: Tuple[str, ...]


class ProviderRouter:
    def select(
        self,
        request: ProviderRequest,
        candidates: Iterable[ProviderCandidate],
        *,
        preferred: str = "",
        allow_degraded: bool = False,
    ) -> ProviderSelection:
        values = tuple(candidates)
        compatible = tuple(
            item for item in values
            if item.available and request.required_capabilities <= item.capabilities
        )
        if not compatible:
            available = tuple(item for item in values if item.available)
            if not available:
                raise CapabilityMismatch(request.required_capabilities)
            closest = min(
                available,
                key=lambda item: (
                    len(request.required_capabilities - item.capabilities),
                    item.cost,
                    item.latency_ms,
                    item.name,
                ),
            )
            raise CapabilityMismatch(request.required_capabilities - closest.capabilities)
        preferred_candidates = tuple(item for item in compatible if item.name == preferred)
        selected = preferred_candidates[0] if preferred_candidates else min(
            compatible, key=lambda item: (item.cost, item.latency_ms, item.name),
        )
        degraded = tuple(sorted(request.optional_capabilities - selected.capabilities))
        if degraded and not allow_degraded:
            raise CapabilityMismatch(degraded)
        return ProviderSelection(selected.name, degraded)
