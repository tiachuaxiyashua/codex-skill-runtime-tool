"""Vendor-neutral adapter ports."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, FrozenSet, Iterable, Mapping, Protocol, Tuple, runtime_checkable

from runtime.ir.models import IRObject


class AdapterCategory(str, Enum):
    FORMAT = "format"
    MODEL_PROVIDER = "model_provider"
    HOST = "host"
    TOOL_PROVIDER = "tool_provider"


@dataclass(frozen=True)
class AdapterDescriptor:
    category: AdapterCategory
    name: str
    version: str
    capabilities: FrozenSet[str] = frozenset()


class DescribedAdapter(Protocol):
    def describe(self) -> AdapterDescriptor: ...


@runtime_checkable
class FormatAdapter(Protocol):
    def describe(self) -> AdapterDescriptor: ...
    def compile(self, inputs: Iterable[Mapping[str, Any]]) -> Tuple[IRObject, ...]: ...


@runtime_checkable
class ModelProviderAdapter(Protocol):
    def describe(self) -> AdapterDescriptor: ...
    def complete(self, request: Mapping[str, Any]) -> Mapping[str, Any]: ...


@runtime_checkable
class HostAdapter(Protocol):
    def describe(self) -> AdapterDescriptor: ...
    def capabilities(self) -> Any: ...
    def start(self, configuration: Mapping[str, Any]) -> Any: ...
    def resume(self, session: Any) -> Any: ...
    def fork(self, session: Any) -> Any: ...
    def turn(self, session: Any, request: Any) -> Any: ...
    def steer(self, session: Any, native_turn_id: str, text: str) -> Any: ...
    def interrupt(self, session: Any, native_turn_id: str) -> None: ...


@runtime_checkable
class ToolProviderAdapter(Protocol):
    def describe(self) -> AdapterDescriptor: ...
    def list_tools(self) -> Tuple[Mapping[str, Any], ...]: ...
    def health(self) -> Mapping[str, Any]: ...
    def execute(self, name: str, arguments: Mapping[str, Any], context: Any) -> Any: ...


PROTOCOL_BY_CATEGORY = {
    AdapterCategory.FORMAT: FormatAdapter,
    AdapterCategory.MODEL_PROVIDER: ModelProviderAdapter,
    AdapterCategory.HOST: HostAdapter,
    AdapterCategory.TOOL_PROVIDER: ToolProviderAdapter,
}
