from __future__ import annotations

import json
from typing import Any, Mapping

from runtime.adapters.ports import AdapterCategory, AdapterDescriptor

from .base import ProviderCapabilities, ProviderRequest, ProviderResult, negotiate_request
from .multimodal import attachment_data, max_attachment_bytes
from .transport import TransportRequest


ANTHROPIC_CAPABILITIES = frozenset({
    "text", "stream", "tools", "structured_output", "vision", "files", "reasoning", "usage",
    "cancel", "prompt_cache",
})


class AnthropicMessagesAdapter:
    def __init__(self, *, transport, api_key: str, base_url: str = "https://api.anthropic.com/v1",
                 anthropic_version: str = "2023-06-01") -> None:
        self.transport = transport
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.anthropic_version = anthropic_version

    def describe(self) -> AdapterDescriptor:
        return AdapterDescriptor(AdapterCategory.MODEL_PROVIDER, "anthropic-messages", self.anthropic_version,
                                 ANTHROPIC_CAPABILITIES)

    def capabilities(self, model: str) -> ProviderCapabilities:
        return ProviderCapabilities(model, ANTHROPIC_CAPABILITIES, modalities=frozenset({"text", "image", "file"}))

    def complete(self, request: ProviderRequest) -> ProviderResult:
        negotiated = negotiate_request(request, self.capabilities(request.model))
        payload = {"model": request.model, "max_tokens": int(request.metadata.get("max_tokens", 4096)),
                   "messages": [_anthropic_message(
                       item,
                       max_bytes=max_attachment_bytes(request.metadata),
                       cache=bool(request.cache.get("messages")),
                   ) for item in request.input], "stream": True}
        if request.tools:
            payload["tools"] = [{"name": item["name"], "description": item.get("description", ""),
                                 "input_schema": item.get("input_schema", {"type": "object"})}
                                for item in request.tools]
        tool_choice = request.metadata.get("tool_choice")
        if tool_choice:
            if str(tool_choice) not in {str(item["name"]) for item in request.tools}:
                raise ValueError(f"tool_choice references unknown tool: {tool_choice}")
            payload["tool_choice"] = {"type": "tool", "name": str(tool_choice)}
        output_config = {}
        if request.structured_output:
            output_config["format"] = {"type": "json_schema", "schema": request.structured_output}
        if request.reasoning.get("effort"):
            output_config["effort"] = str(request.reasoning["effort"])
        if output_config:
            payload["output_config"] = output_config
        if request.reasoning.get("budget_tokens") is not None:
            payload["thinking"] = {
                "type": "enabled",
                "budget_tokens": int(request.reasoning["budget_tokens"]),
            }
        elif request.reasoning.get("type") == "adaptive" or request.reasoning.get("adaptive"):
            payload["thinking"] = {"type": "adaptive"}
        transport_request = TransportRequest(
            "POST", f"{self.base_url}/messages",
            {"x-api-key": self.api_key, "anthropic-version": self.anthropic_version,
             "content-type": "application/json"}, payload, idempotency_key=request.idempotency_key,
        )
        normalized = list(_normalize_anthropic_stream(self.transport.stream(transport_request)))
        return ProviderResult.from_events("anthropic-messages", normalized, negotiated.degraded_capabilities)


def _anthropic_message(item: Mapping[str, Any], *, max_bytes: int, cache: bool) -> Mapping[str, Any]:
    if "content" in item:
        content = [_anthropic_content(block, max_bytes=max_bytes) for block in item.get("content") or ()]
    else:
        content = [{"type": "text", "text": item.get("text", "")}]
    if cache and content:
        content[-1] = {**content[-1], "cache_control": {"type": "ephemeral"}}
    return {"role": item.get("role", "user"), "content": content}


def _anthropic_content(block: Mapping[str, Any], *, max_bytes: int) -> Mapping[str, Any]:
    kind = block.get("type")
    if kind == "image":
        if block.get("url"):
            source = {"type": "url", "url": str(block["url"])}
        else:
            source = {"type": "base64", "media_type": str(block.get("media_type") or ""),
                      "data": attachment_data(block, max_bytes=max_bytes)}
        return {"type": "image", "source": source}
    if kind == "file":
        if block.get("url"):
            source = {"type": "url", "url": str(block["url"])}
        else:
            source = {"type": "base64", "media_type": str(block.get("media_type") or ""),
                      "data": attachment_data(block, max_bytes=max_bytes)}
        result = {"type": "document", "source": source}
        if block.get("filename"):
            result["title"] = str(block["filename"])
        return result
    return dict(block)


def _normalize_anthropic_stream(events):
    response_id = None
    usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_input_tokens": 0,
        "reasoning_tokens": 0,
    }
    tools = {}

    def merge_usage(value):
        if not isinstance(value, Mapping):
            return
        fields = {
            "input_tokens": "input_tokens",
            "output_tokens": "output_tokens",
            "cache_read_input_tokens": "cached_input_tokens",
        }
        for source, target in fields.items():
            if value.get(source) is not None:
                usage[target] = int(value[source])

    def finish_tool(index):
        tool = tools.pop(index, None)
        if tool is None:
            return None
        fragments = "".join(tool["fragments"])
        streamed = json.loads(fragments) if fragments else {}
        arguments = dict(tool["input"])
        if isinstance(streamed, Mapping):
            arguments.update(streamed)
        return {
            "type": "tool_call",
            "tool_call_id": tool["id"],
            "name": tool["name"],
            "arguments": arguments,
        }

    for event in events:
        kind = event.get("type")
        if kind == "message_start":
            message = event.get("message", {})
            response_id = message.get("id") or response_id
            merge_usage(message.get("usage", {}))
            continue
        if kind == "content_block_start":
            index = int(event.get("index", 0))
            block = event.get("content_block", {})
            if block.get("type") == "text":
                yield {"type": "text_delta", "text": block.get("text", "")}
            elif block.get("type") == "tool_use":
                tools[index] = {
                    "id": block["id"],
                    "name": block["name"],
                    "input": dict(block.get("input") or {}),
                    "fragments": [],
                }
            elif block.get("type") in {"thinking", "redacted_thinking"}:
                yield {"type": "vendor_event", "event": {"type": kind, "redacted": True}}
            continue
        if kind == "content_block_delta":
            index = int(event.get("index", 0))
            delta = event.get("delta", {})
            delta_type = delta.get("type")
            if delta_type == "text_delta":
                yield {"type": "text_delta", "text": delta.get("text", "")}
            elif delta_type == "input_json_delta" and index in tools:
                tools[index]["fragments"].append(str(delta.get("partial_json", "")))
            elif delta_type in {"thinking_delta", "signature_delta"}:
                yield {"type": "vendor_event", "event": {"type": delta_type, "redacted": True}}
            continue
        if kind == "content_block_stop":
            tool_event = finish_tool(int(event.get("index", 0)))
            if tool_event is not None:
                yield tool_event
            continue
        if kind == "message_delta":
            merge_usage(event.get("usage", {}))
            continue
        if kind == "message_stop":
            message = event.get("message", {})
            response_id = message.get("id") or response_id
            merge_usage(message.get("usage", {}))
            merge_usage(event.get("usage", {}))
            for index in sorted(tuple(tools)):
                tool_event = finish_tool(index)
                if tool_event is not None:
                    yield tool_event
            yield {"type": "usage", **usage}
            yield {"type": "completed", "response_id": response_id}
            continue
        if kind == "error":
            yield {"type": "failed", "message": str(event.get("error") or event)}
            continue
        yield {"type": "vendor_event", "event": dict(event)}
