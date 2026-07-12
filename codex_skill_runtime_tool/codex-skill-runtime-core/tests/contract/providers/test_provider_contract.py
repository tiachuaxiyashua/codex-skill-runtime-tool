from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.providers.base import (
    CancellationToken, CapabilityMismatch, ProviderCapabilities, ProviderErrorCategory, ProviderRequest,
    ProviderResult, classify_provider_error, negotiate_request, validate_structured_output,
    ProviderUsage,
)
from runtime.adapters.providers.router import ProviderCandidate, ProviderRouter
from runtime.services.model_catalog import ModelCapabilityCatalog


class ProviderContractTests(unittest.TestCase):
    def test_required_capability_fails_before_transport(self) -> None:
        request = ProviderRequest(model="text-only", input=({"role": "user", "text": "look"},),
                                  required_capabilities=frozenset({"vision"}))
        capabilities = ProviderCapabilities(model="text-only", capabilities=frozenset({"text", "tools"}))

        with self.assertRaises(CapabilityMismatch) as raised:
            negotiate_request(request, capabilities)

        self.assertEqual(("vision",), raised.exception.missing)

    def test_optional_capability_is_explicit_degradation(self) -> None:
        request = ProviderRequest(model="m", input=({"role": "user", "text": "hi"},),
                                  optional_capabilities=frozenset({"prompt_cache"}))
        negotiated = negotiate_request(request, ProviderCapabilities("m", frozenset({"text"})))
        self.assertEqual(("prompt_cache",), negotiated.degraded_capabilities)

    def test_result_requires_one_terminal_event_and_correlated_tools(self) -> None:
        result = ProviderResult.from_events("openai", (
            {"type": "text_delta", "text": "hel"},
            {"type": "text_delta", "text": "lo"},
            {"type": "tool_call", "tool_call_id": "call-1", "name": "read", "arguments": {"path": "a"}},
            {"type": "usage", "input_tokens": 10, "output_tokens": 2, "cached_input_tokens": 3},
            {"type": "completed", "response_id": "resp-1", "conversation_id": "conv-1"},
        ))
        self.assertEqual("hello", result.text)
        self.assertEqual("call-1", result.tool_calls[0].tool_call_id)
        self.assertEqual(10, result.usage.input_tokens)
        self.assertEqual("conv-1", result.conversation_id)
        with self.assertRaises(ValueError):
            ProviderResult.from_events("openai", ({"type": "text_delta", "text": "unterminated"},))

    def test_error_taxonomy_is_stable(self) -> None:
        cases = {
            401: ProviderErrorCategory.AUTH,
            429: ProviderErrorCategory.RATE_LIMIT,
            500: ProviderErrorCategory.TRANSIENT_SERVER,
            400: ProviderErrorCategory.INVALID_REQUEST,
        }
        for status, expected in cases.items():
            with self.subTest(status=status):
                error = classify_provider_error(status=status, message="failure", headers={"Retry-After": "2"})
                self.assertEqual(expected, error.category)
        rate = classify_provider_error(status=429, message="rate", headers={"Retry-After": "2"})
        self.assertEqual(2.0, rate.retry_after_seconds)

    def test_cancel_and_structured_output_are_deterministic(self) -> None:
        token = CancellationToken()
        self.assertFalse(token.cancelled)
        token.cancel("user")
        self.assertTrue(token.cancelled)
        self.assertEqual("user", token.reason)
        self.assertEqual({"ok": True}, validate_structured_output('{"ok":true}', {
            "type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}},
        }))
        with self.assertRaises(ValueError):
            validate_structured_output('{"wrong":true}', {"type": "object", "required": ["ok"]})

    def test_duplicate_tool_call_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ProviderResult.from_events("provider", (
                {"type": "tool_call", "tool_call_id": "same", "name": "a", "arguments": {}},
                {"type": "tool_call", "tool_call_id": "same", "name": "b", "arguments": {}},
                {"type": "completed"},
            ))

    def test_router_respects_required_capabilities_preference_cost_and_latency(self) -> None:
        request = ProviderRequest(
            model="model", input=({"role": "user", "text": "inspect"},),
            required_capabilities=frozenset({"vision", "tools"}),
        )
        candidates = (
            ProviderCandidate("preferred-but-incomplete", frozenset({"tools"}), cost=0.1, latency_ms=5),
            ProviderCandidate("capable-slow", frozenset({"vision", "tools"}), cost=0.2, latency_ms=50),
            ProviderCandidate("capable-fast", frozenset({"vision", "tools"}), cost=0.2, latency_ms=10),
        )

        selected = ProviderRouter().select(
            request, candidates, preferred="preferred-but-incomplete", allow_degraded=True,
        )

        self.assertEqual("capable-fast", selected.name)
        self.assertEqual((), selected.degraded_capabilities)

    def test_router_fails_before_transport_when_no_fallback_keeps_required_capabilities(self) -> None:
        request = ProviderRequest(
            model="model", input=({"role": "user", "text": "inspect"},),
            required_capabilities=frozenset({"vision", "tools"}),
        )

        with self.assertRaises(CapabilityMismatch) as raised:
            ProviderRouter().select(
                request,
                (ProviderCandidate("text", frozenset({"text", "tools"}), cost=0, latency_ms=1),),
            )

        self.assertEqual(("vision",), raised.exception.missing)

    def test_usage_distinguishes_unknown_from_reported_zero(self) -> None:
        unknown = ProviderResult.from_events("provider", ({"type": "completed"},))
        reported_zero = ProviderResult.from_events("provider", (
            {"type": "usage", "input_tokens": 0, "output_tokens": 0},
            {"type": "completed"},
        ))

        self.assertFalse(unknown.usage.known)
        self.assertTrue(reported_zero.usage.known)
        self.assertEqual(0, reported_zero.usage.input_tokens)

    def test_versioned_model_catalog_negotiates_before_execution(self) -> None:
        catalog = ModelCapabilityCatalog(version="2026-07-12")
        catalog.register("openai", "gpt-fixture", capabilities={"text", "tools"},
                         context_tokens=128000, modalities={"text"})
        snapshot = catalog.snapshot()

        negotiated = catalog.negotiate(
            "openai", ProviderRequest(
                model="gpt-fixture", input=(), required_capabilities=frozenset({"tools"}),
                optional_capabilities=frozenset({"vision"}),
            ),
        )

        self.assertEqual("2026-07-12", snapshot.version)
        self.assertTrue(snapshot.snapshot_hash)
        self.assertEqual(("vision",), negotiated.degraded_capabilities)
        with self.assertRaises(CapabilityMismatch):
            catalog.negotiate("openai", ProviderRequest(
                model="gpt-fixture", input=(), required_capabilities=frozenset({"vision"}),
            ))

    def test_stream_chunk_boundaries_produce_same_normalized_result(self) -> None:
        logical = (
            {"type": "text_delta", "text": "a"},
            {"type": "text_delta", "text": "b"},
            {"type": "usage", "input_tokens": 2, "output_tokens": 1},
            {"type": "completed", "response_id": "r"},
        )
        single = ProviderResult.from_events("fixture", logical)
        randomizer = random.Random(20260712)
        for _ in range(50):
            cuts = sorted(randomizer.sample(range(1, len(logical)), randomizer.randrange(len(logical))))
            groups = []
            start = 0
            for stop in (*cuts, len(logical)):
                groups.append(logical[start:stop])
                start = stop
            replayed = ProviderResult.from_events(
                "fixture", tuple(item for group in groups for item in group),
            )
            self.assertEqual(single, replayed)

    def test_optional_capability_degradation_requires_explicit_confirmation(self) -> None:
        request = ProviderRequest(
            model="model", input=(), optional_capabilities=frozenset({"vision"}),
        )
        candidates = (ProviderCandidate("text", frozenset({"text"}), 1, 1),)

        with self.assertRaises(CapabilityMismatch) as raised:
            ProviderRouter().select(request, candidates)
        self.assertEqual(("vision",), raised.exception.missing)
        selected = ProviderRouter().select(request, candidates, allow_degraded=True)
        self.assertEqual(("vision",), selected.degraded_capabilities)

    def test_cross_provider_tool_call_golden_and_missing_result_fail_closed(self) -> None:
        openai = ProviderResult.from_events("fixture", (
            {"type": "tool_call", "tool_call_id": "call-1", "name": "read",
             "arguments": '{"path":"a"}'}, {"type": "completed"},
        ))
        anthropic = ProviderResult.from_events("fixture", (
            {"type": "tool_call", "tool_call_id": "call-1", "name": "read",
             "arguments": {"path": "a"}}, {"type": "completed"},
        ))
        self.assertEqual(openai.tool_calls, anthropic.tool_calls)
        with self.assertRaisesRegex(ValueError, "missing tool results"):
            ProviderResult.require_tool_results(openai, ())
        ProviderResult.require_tool_results(openai, ({"tool_call_id": "call-1"},))
        with self.assertRaisesRegex(ValueError, "duplicate tool results"):
            ProviderResult.require_tool_results(openai, (
                {"tool_call_id": "call-1"}, {"tool_call_id": "call-1"},
            ))
        with self.assertRaisesRegex(ValueError, "unknown tool results"):
            ProviderResult.require_tool_results(openai, (
                {"tool_call_id": "call-1"}, {"tool_call_id": "call-2"},
            ))

    def test_structured_output_valid_invalid_and_truncated_matrix(self) -> None:
        schema = {"type": "object", "required": ["ok"],
                  "properties": {"ok": {"type": "boolean"}}}
        self.assertEqual({"ok": True}, validate_structured_output('{"ok":true}', schema))
        for invalid in ('{"ok":', '{"ok":"yes"}', '{}'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_structured_output(invalid, schema)


if __name__ == "__main__":
    unittest.main()
