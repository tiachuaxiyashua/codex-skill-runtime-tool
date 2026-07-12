#!/usr/bin/env python3
"""Run official OpenAI and Anthropic qualification calls and emit redacted evidence."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_ROOT = PROJECT_ROOT / "codex-skill-runtime-core"
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.providers.anthropic_messages import AnthropicMessagesAdapter
from runtime.adapters.providers.base import ProviderRequest, ProviderResult
from runtime.adapters.providers.openai_responses import OpenAIResponsesAdapter
from runtime.adapters.providers.transport import RetryingTransport, UrllibSseTransport


LIVE_TOKEN = "RUNTIME_PROVIDER_LIVE_OK"
IMAGE_DATA = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42Y"
    "AAAAASUVORK5CYII="
)


class QualificationError(RuntimeError):
    pass


def build_request(provider: str, model: str) -> ProviderRequest:
    if provider not in {"openai", "anthropic"}:
        raise ValueError(f"unknown provider: {provider}")
    reasoning = (
        {"effort": "low", "summary": "auto"}
        if provider == "openai"
        else {"effort": "low", "budget_tokens": 1024}
    )
    return ProviderRequest(
        model=model,
        input=({
            "role": "user",
            "content": (
                {
                    "type": "text",
                    "text": (
                        "This is an authorized provider qualification. Call runtime_probe exactly once "
                        f"with token {LIVE_TOKEN}."
                    ),
                },
                {"type": "image", "media_type": "image/png", "data": IMAGE_DATA},
            ),
        },),
        required_capabilities=frozenset({"stream", "tools", "vision", "reasoning", "usage"}),
        tools=({
            "name": "runtime_probe",
            "description": "Return the qualification token.",
            "input_schema": {
                "type": "object",
                "properties": {"token": {"type": "string"}},
                "required": ["token"],
                "additionalProperties": False,
            },
        },),
        modalities=("text", "image"),
        reasoning=reasoning,
        cache={"messages": True} if provider == "anthropic" else {},
        metadata={
            "tool_choice": "runtime_probe",
            "max_tokens": 2048,
            "max_attachment_bytes": 1024 * 1024,
        },
        idempotency_key=f"runtime-p1-{provider}-qualification-v1",
    )


def validate_result(provider: str, model: str, result: ProviderResult) -> Mapping[str, Any]:
    if result.status != "SUCCESS":
        raise QualificationError(f"{provider} returned terminal status {result.status}")
    if not result.response_id:
        raise QualificationError(f"{provider} response has no stable response id")
    calls = [call for call in result.tool_calls if call.name == "runtime_probe"]
    if len(calls) != 1:
        raise QualificationError(f"{provider} expected one runtime_probe call, received {len(calls)}")
    if calls[0].arguments.get("token") != LIVE_TOKEN:
        raise QualificationError(f"{provider} returned the wrong qualification token")
    usage = result.usage
    if not usage.known or usage.input_tokens <= 0 or usage.output_tokens <= 0:
        raise QualificationError(f"{provider} did not report nonzero input/output usage")
    for event in result.events:
        if _contains_unredacted_reasoning(event.data):
            raise QualificationError(f"{provider} exposed private reasoning in normalized events")
    return {
        "provider": provider,
        "model": model,
        "status": result.status,
        "response_id": result.response_id,
        "tool_calls": [{"name": calls[0].name, "arguments": dict(calls[0].arguments)}],
        "usage": {
            "known": usage.known,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cached_input_tokens": usage.cached_input_tokens,
            "reasoning_tokens": usage.reasoning_tokens,
        },
        "event_types": [event.type for event in result.events],
        "text_length": len(result.text),
        "official_endpoint": (
            "https://api.openai.com/v1/responses"
            if provider == "openai"
            else "https://api.anthropic.com/v1/messages"
        ),
    }


def _contains_unredacted_reasoning(value: Any) -> bool:
    if isinstance(value, Mapping):
        if value.get("redacted") is True:
            return False
        for key, item in value.items():
            if str(key) in {"thinking", "signature", "reasoning_text"} and item:
                return True
            if _contains_unredacted_reasoning(item):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_contains_unredacted_reasoning(item) for item in value)
    return False


def qualify(provider: str, *, api_key: str, model: str) -> Mapping[str, Any]:
    transport = RetryingTransport(UrllibSseTransport(), max_attempts=3)
    if provider == "openai":
        adapter = OpenAIResponsesAdapter(
            transport=transport, api_key=api_key, base_url="https://api.openai.com/v1",
        )
    elif provider == "anthropic":
        adapter = AnthropicMessagesAdapter(
            transport=transport, api_key=api_key, base_url="https://api.anthropic.com/v1",
        )
    else:
        raise ValueError(f"unknown provider: {provider}")
    return validate_result(provider, model, adapter.complete(build_request(provider, model)))


def _selected(value: str) -> Iterable[str]:
    return ("openai", "anthropic") if value == "all" else (value,)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=("all", "openai", "anthropic"), default="all")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    configuration = {
        "openai": (os.environ.get("OPENAI_API_KEY", ""), os.environ.get("OPENAI_LIVE_MODEL", "")),
        "anthropic": (
            os.environ.get("ANTHROPIC_API_KEY", ""), os.environ.get("ANTHROPIC_LIVE_MODEL", ""),
        ),
    }
    missing = []
    for provider in _selected(args.provider):
        key, model = configuration[provider]
        if not key.strip():
            missing.append(f"{provider} API key")
        if not model.strip():
            missing.append(f"{provider} live model")
    if missing:
        print("missing required live provider configuration: " + ", ".join(missing), file=sys.stderr)
        return 2

    evidence = []
    try:
        for provider in _selected(args.provider):
            key, model = configuration[provider]
            evidence.append(qualify(provider, api_key=key, model=model))
    except Exception as exc:
        print(f"live provider qualification failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    payload = {"schema_version": 1, "qualified": evidence}
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(args.output.suffix + ".tmp")
        temporary.write_text(rendered, encoding="utf-8")
        temporary.replace(args.output)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
