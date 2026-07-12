from __future__ import annotations

import json
from typing import Any, Iterable, Mapping

from runtime.adapters.ports import AdapterCategory, AdapterDescriptor

from .base import ProviderCapabilities, ProviderRequest, ProviderResult, negotiate_request
from .multimodal import attachment_data, data_url, max_attachment_bytes
from .transport import TransportRequest


OPENAI_CAPABILITIES = frozenset({
    "text", "stream", "tools", "structured_output", "vision", "files", "reasoning", "usage",
    "cancel", "conversation_state",
})


class OpenAIResponsesAdapter:
    def __init__(self, *, transport, api_key: str, base_url: str = "https://api.openai.com/v1") -> None:
        self.transport = transport
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def describe(self) -> AdapterDescriptor:
        return AdapterDescriptor(AdapterCategory.MODEL_PROVIDER, "openai-responses", "v1", OPENAI_CAPABILITIES)

    def capabilities(self, model: str) -> ProviderCapabilities:
        return ProviderCapabilities(model, OPENAI_CAPABILITIES, modalities=frozenset({"text", "image", "file"}))

    def complete(self, request: ProviderRequest) -> ProviderResult:
        negotiated = negotiate_request(request, self.capabilities(request.model))
        payload = {
            "model": request.model,
            "input": [_openai_input(item, max_bytes=max_attachment_bytes(request.metadata))
                      for item in request.input],
            "stream": True,
        }
        if request.previous_response_id:
            payload["previous_response_id"] = request.previous_response_id
        if request.conversation_id:
            payload["conversation"] = request.conversation_id
        if request.tools:
            payload["tools"] = [_openai_tool(item) for item in request.tools]
        tool_choice = request.metadata.get("tool_choice")
        if tool_choice:
            if str(tool_choice) not in {str(item["name"]) for item in request.tools}:
                raise ValueError(f"tool_choice references unknown tool: {tool_choice}")
            payload["tool_choice"] = {"type": "function", "name": str(tool_choice)}
        if request.structured_output:
            payload["text"] = {"format": {"type": "json_schema", "schema": request.structured_output}}
        if request.reasoning:
            payload["reasoning"] = dict(request.reasoning)
        transport_request = TransportRequest(
            "POST", f"{self.base_url}/responses",
            {"authorization": f"Bearer {self.api_key}", "content-type": "application/json"},
            payload, idempotency_key=request.idempotency_key,
        )
        normalized = _flatten(_normalize_openai_event(event) for event in self.transport.stream(transport_request))
        return ProviderResult.from_events("openai-responses", normalized, negotiated.degraded_capabilities)


def _openai_input(item: Mapping[str, Any], *, max_bytes: int) -> Mapping[str, Any]:
    if "content" in item:
        return {**dict(item), "content": [_openai_content(block, max_bytes=max_bytes)
                                           for block in item.get("content") or ()]}
    return {"role": item.get("role", "user"), "content": [{"type": "input_text", "text": item.get("text", "")}]}


def _openai_content(block: Mapping[str, Any], *, max_bytes: int) -> Mapping[str, Any]:
    kind = block.get("type")
    if kind == "text":
        return {"type": "input_text", "text": str(block.get("text", ""))}
    if kind == "image":
        url = block.get("url")
        if not url:
            data = attachment_data(block, max_bytes=max_bytes)
            url = data_url(str(block.get("media_type") or ""), data)
        return {"type": "input_image", "image_url": str(url)}
    if kind == "file":
        result = {"type": "input_file"}
        if block.get("file_id"):
            result["file_id"] = str(block["file_id"])
        else:
            data = attachment_data(block, max_bytes=max_bytes)
            result["file_data"] = data_url(str(block.get("media_type") or ""), data)
        if block.get("filename"):
            result["filename"] = str(block["filename"])
        return result
    return dict(block)


def _openai_tool(item: Mapping[str, Any]) -> Mapping[str, Any]:
    return {"type": "function", "name": item["name"], "description": item.get("description", ""),
            "parameters": item.get("input_schema", {"type": "object"})}


def _normalize_openai_event(event: Mapping[str, Any]) -> Mapping[str, Any]:
    kind = event.get("type")
    if kind == "response.output_text.delta":
        return {"type": "text_delta", "text": event.get("delta", "")}
    if kind == "response.output_item.done" and event.get("item", {}).get("type") == "function_call":
        item = event["item"]
        return {"type": "tool_call", "tool_call_id": item.get("call_id") or item.get("id"),
                "name": item["name"], "arguments": item.get("arguments", "{}")}
    if kind == "response.completed":
        response = event.get("response", {})
        usage = response.get("usage", {})
        return ({"type": "usage", "input_tokens": usage.get("input_tokens", 0),
                 "output_tokens": usage.get("output_tokens", 0),
                 "cached_input_tokens": usage.get("input_tokens_details", {}).get("cached_tokens", 0),
                 "reasoning_tokens": usage.get("output_tokens_details", {}).get("reasoning_tokens", 0)},
                {"type": "completed", "response_id": response.get("id"),
                 "conversation_id": (response.get("conversation") or {}).get("id")})
    if kind in {"response.failed", "error"}:
        return {"type": "failed", "message": str(event.get("error") or event)}
    if kind in {"response.cancelled", "response.canceled"}:
        return {"type": "cancelled"}
    return {"type": "vendor_event", "event": dict(event)}


def _flatten(events: Iterable[Any]):
    for event in events:
        if isinstance(event, tuple):
            yield from event
        else:
            yield event
