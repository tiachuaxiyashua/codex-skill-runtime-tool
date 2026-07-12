from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, FrozenSet, Iterable, Mapping, Optional, Tuple


JsonMap = Mapping[str, Any]


class ProviderErrorCategory(str, Enum):
    AUTH = "AUTH"
    RATE_LIMIT = "RATE_LIMIT"
    TRANSIENT_SERVER = "TRANSIENT_SERVER"
    TIMEOUT = "TIMEOUT"
    CONTEXT = "CONTEXT"
    INVALID_REQUEST = "INVALID_REQUEST"
    TOOL = "TOOL"
    CANCELLED = "CANCELLED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ProviderError(Exception):
    category: ProviderErrorCategory
    message: str
    status: Optional[int] = None
    retry_after_seconds: Optional[float] = None
    retryable: bool = False

    def __str__(self) -> str:
        return self.message


class CapabilityMismatch(ProviderError):
    def __init__(self, missing: Iterable[str]) -> None:
        self.missing = tuple(sorted(set(missing)))
        super().__init__(ProviderErrorCategory.INVALID_REQUEST,
                         f"missing provider capabilities: {', '.join(self.missing)}")


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason = ""

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason

    def cancel(self, reason: str = "cancelled") -> None:
        self._reason = reason
        self._event.set()

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise ProviderError(ProviderErrorCategory.CANCELLED, self.reason or "cancelled")


@dataclass(frozen=True)
class ProviderCapabilities:
    model: str
    capabilities: FrozenSet[str]
    context_tokens: int = 0
    modalities: FrozenSet[str] = frozenset({"text"})
    extensions: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderRequest:
    model: str
    input: Tuple[JsonMap, ...]
    required_capabilities: FrozenSet[str] = frozenset()
    optional_capabilities: FrozenSet[str] = frozenset()
    tools: Tuple[JsonMap, ...] = ()
    structured_output: Optional[JsonMap] = None
    modalities: Tuple[str, ...] = ("text",)
    reasoning: JsonMap = field(default_factory=dict)
    cache: JsonMap = field(default_factory=dict)
    previous_response_id: Optional[str] = None
    conversation_id: Optional[str] = None
    metadata: JsonMap = field(default_factory=dict)
    idempotency_key: Optional[str] = None


@dataclass(frozen=True)
class NegotiatedRequest:
    request: ProviderRequest
    degraded_capabilities: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ProviderUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    known: bool = False


@dataclass(frozen=True)
class ProviderToolCall:
    tool_call_id: str
    name: str
    arguments: JsonMap


@dataclass(frozen=True)
class ProviderEvent:
    type: str
    data: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderResult:
    provider: str
    status: str
    text: str = ""
    tool_calls: Tuple[ProviderToolCall, ...] = ()
    usage: ProviderUsage = ProviderUsage()
    response_id: Optional[str] = None
    conversation_id: Optional[str] = None
    events: Tuple[ProviderEvent, ...] = ()
    degraded_capabilities: Tuple[str, ...] = ()

    @classmethod
    def from_events(cls, provider: str, raw_events: Iterable[Mapping[str, Any]],
                    degraded_capabilities: Iterable[str] = ()) -> "ProviderResult":
        events, text, tools = [], [], []
        usage = ProviderUsage()
        response_id = conversation_id = None
        terminal = None
        for raw in raw_events:
            value = dict(raw)
            event_type = str(value.pop("type"))
            events.append(ProviderEvent(event_type, value))
            if event_type == "text_delta":
                text.append(str(value.get("text", "")))
            elif event_type == "tool_call":
                arguments = value.get("arguments", {})
                if isinstance(arguments, str):
                    arguments = json.loads(arguments or "{}")
                tools.append(ProviderToolCall(str(value["tool_call_id"]), str(value["name"]), dict(arguments)))
            elif event_type == "usage":
                usage = ProviderUsage(
                    int(value.get("input_tokens", usage.input_tokens)),
                    int(value.get("output_tokens", usage.output_tokens)),
                    int(value.get("cached_input_tokens", usage.cached_input_tokens)),
                    int(value.get("reasoning_tokens", usage.reasoning_tokens)),
                    True,
                )
            elif event_type in {"completed", "failed", "cancelled"}:
                if terminal is not None:
                    raise ValueError("provider stream contains multiple terminal events")
                terminal = event_type
                response_id = value.get("response_id")
                conversation_id = value.get("conversation_id")
        if terminal is None:
            raise ValueError("provider stream ended without a terminal event")
        tool_ids = [item.tool_call_id for item in tools]
        if len(tool_ids) != len(set(tool_ids)):
            raise ValueError("provider stream contains duplicate tool_call_id")
        status = {"completed": "SUCCESS", "failed": "FAILED", "cancelled": "CANCELLED"}[terminal]
        return cls(provider, status, "".join(text), tuple(tools), usage, response_id, conversation_id,
                   tuple(events), tuple(sorted(set(degraded_capabilities))))

    @staticmethod
    def require_tool_results(result: "ProviderResult", tool_results: Iterable[Mapping[str, Any]]) -> None:
        expected = {item.tool_call_id for item in result.tool_calls}
        received = [str(item.get("tool_call_id", "")) for item in tool_results]
        duplicates = sorted({item for item in received if received.count(item) > 1})
        if duplicates:
            raise ValueError(f"duplicate tool results: {', '.join(duplicates)}")
        unknown = sorted(set(received) - expected)
        if unknown:
            raise ValueError(f"unknown tool results: {', '.join(unknown)}")
        missing = sorted(expected - set(received))
        if missing:
            raise ValueError(f"missing tool results: {', '.join(missing)}")


def negotiate_request(request: ProviderRequest, capabilities: ProviderCapabilities) -> NegotiatedRequest:
    missing = request.required_capabilities - capabilities.capabilities
    requested_modalities = set(request.modalities)
    for item in request.input:
        content = item.get("content") if isinstance(item, Mapping) else None
        if not isinstance(content, (list, tuple)):
            continue
        for block in content:
            if isinstance(block, Mapping) and block.get("type") in {"image", "file", "audio"}:
                requested_modalities.add(str(block["type"]))
    missing_modalities = requested_modalities - set(capabilities.modalities)
    missing = set(missing).union(f"modality:{item}" for item in missing_modalities)
    if missing:
        raise CapabilityMismatch(missing)
    degraded = request.optional_capabilities - capabilities.capabilities
    return NegotiatedRequest(request, tuple(sorted(degraded)))


def classify_provider_error(*, status: Optional[int], message: str,
                            headers: Mapping[str, str] = None) -> ProviderError:
    normalized = message.lower()
    if status in {401, 403}:
        category = ProviderErrorCategory.AUTH
    elif status == 429:
        category = ProviderErrorCategory.RATE_LIMIT
    elif status is not None and status >= 500:
        category = ProviderErrorCategory.TRANSIENT_SERVER
    elif "timeout" in normalized or "timed out" in normalized:
        category = ProviderErrorCategory.TIMEOUT
    elif "context" in normalized and ("length" in normalized or "window" in normalized):
        category = ProviderErrorCategory.CONTEXT
    elif status is not None and 400 <= status < 500:
        category = ProviderErrorCategory.INVALID_REQUEST
    else:
        category = ProviderErrorCategory.UNKNOWN
    retry_after = None
    raw_retry = (headers or {}).get("Retry-After") or (headers or {}).get("retry-after")
    if raw_retry:
        try:
            retry_after = float(raw_retry)
        except ValueError:
            pass
    return ProviderError(category, message, status, retry_after,
                         category in {ProviderErrorCategory.RATE_LIMIT, ProviderErrorCategory.TRANSIENT_SERVER,
                                      ProviderErrorCategory.TIMEOUT})


def validate_structured_output(text: str, schema: Mapping[str, Any]) -> Any:
    value = json.loads(text)
    expected_type = schema.get("type")
    if expected_type == "object" and not isinstance(value, dict):
        raise ValueError("structured output must be an object")
    if expected_type == "array" and not isinstance(value, list):
        raise ValueError("structured output must be an array")
    if isinstance(value, dict):
        missing = [key for key in schema.get("required", ()) if key not in value]
        if missing:
            raise ValueError(f"structured output missing required fields: {', '.join(missing)}")
        for key, property_schema in schema.get("properties", {}).items():
            if key not in value:
                continue
            kind = property_schema.get("type")
            checks = {"string": str, "boolean": bool, "integer": int, "number": (int, float),
                      "object": dict, "array": list}
            if kind in checks and not isinstance(value[key], checks[kind]):
                raise ValueError(f"structured output field {key} must be {kind}")
    return value
