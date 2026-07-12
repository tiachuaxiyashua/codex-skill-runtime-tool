"""Observable host capability negotiation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Mapping, Tuple

from runtime.adapters.providers.base import ProviderRequest
from runtime.adapters.providers.router import ProviderCandidate, ProviderRouter, ProviderSelection


@dataclass(frozen=True)
class HostCapabilityRecord:
    name: str
    version: str
    capabilities: Tuple[str, ...]


@dataclass(frozen=True)
class HostCapabilitySnapshot:
    hosts: Tuple[HostCapabilityRecord, ...]
    common_capabilities: Tuple[str, ...]
    snapshot_hash: str


class HostCapabilityService:
    def __init__(self, hosts: Mapping[str, object], *, provider_router: ProviderRouter = None) -> None:
        self.hosts = dict(hosts)
        self.provider_router = provider_router or ProviderRouter()

    def snapshot(self) -> HostCapabilitySnapshot:
        records = tuple(sorted((
            HostCapabilityRecord(
                str(capabilities.name),
                str(capabilities.version),
                tuple(sorted(capabilities.capabilities)),
            )
            for capabilities in (host.capabilities() for host in self.hosts.values())
        ), key=lambda item: item.name))
        common = set(records[0].capabilities) if records else set()
        for record in records[1:]:
            common.intersection_update(record.capabilities)
        payload = [record.__dict__ for record in records]
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return HostCapabilitySnapshot(records, tuple(sorted(common)), digest)

    def route_provider(
        self,
        request: ProviderRequest,
        candidates: Tuple[ProviderCandidate, ...],
        *,
        preferred: str = "",
        allow_degraded: bool = False,
    ) -> ProviderSelection:
        return self.provider_router.select(
            request, candidates, preferred=preferred, allow_degraded=allow_degraded,
        )
