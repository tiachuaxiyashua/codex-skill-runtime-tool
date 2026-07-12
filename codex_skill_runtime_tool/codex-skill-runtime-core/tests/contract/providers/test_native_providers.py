from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.providers.anthropic_messages import AnthropicMessagesAdapter
from runtime.adapters.providers.base import ProviderRequest
from runtime.adapters.providers.openai_responses import OpenAIResponsesAdapter


class RecordingTransport:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def stream(self, request):
        self.calls.append(request)
        return iter(self.response)


class NativeProviderTests(unittest.TestCase):
    @staticmethod
    def _openai_terminal():
        return ({"type": "response.completed", "response": {"id": "resp", "usage": {}}},)

    @staticmethod
    def _anthropic_terminal():
        return ({"type": "message_stop", "message": {"id": "msg"}, "usage": {}},)

    def test_openai_responses_normalizes_text_tool_usage_and_state(self) -> None:
        transport = RecordingTransport((
            {"type": "response.output_text.delta", "delta": "hello"},
            {"type": "response.output_item.done", "item": {"type": "function_call", "call_id": "c1",
                                                              "name": "read", "arguments": '{"path":"a"}'}},
            {"type": "response.completed", "response": {"id": "resp-1", "conversation": {"id": "conv-1"},
                                                            "usage": {"input_tokens": 8, "output_tokens": 3}}},
        ))
        adapter = OpenAIResponsesAdapter(transport=transport, api_key="test")
        result = adapter.complete(ProviderRequest(
            model="gpt-test", input=({"role": "user", "text": "go"},), previous_response_id="resp-0",
            tools=({"name": "read", "input_schema": {"type": "object"}},),
        ))
        self.assertEqual("hello", result.text)
        self.assertEqual("c1", result.tool_calls[0].tool_call_id)
        self.assertEqual("resp-1", result.response_id)
        self.assertEqual("resp-0", transport.calls[0].json["previous_response_id"])

    def test_anthropic_messages_normalizes_cache_tool_and_usage(self) -> None:
        transport = RecordingTransport((
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "hi"}},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t1",
                                                                             "name": "read", "input": {"path": "a"}}},
            {"type": "message_delta", "usage": {"output_tokens": 4}},
            {"type": "message_stop", "message": {"id": "msg-1"},
             "usage": {"input_tokens": 9, "cache_read_input_tokens": 5, "output_tokens": 4}},
        ))
        adapter = AnthropicMessagesAdapter(transport=transport, api_key="test")
        result = adapter.complete(ProviderRequest(
            model="claude-test", input=({"role": "user", "text": "go"},),
            tools=({"name": "read", "input_schema": {"type": "object"}},), cache={"system": True},
        ))
        self.assertEqual("hi", result.text)
        self.assertEqual("t1", result.tool_calls[0].tool_call_id)
        self.assertEqual(5, result.usage.cached_input_tokens)
        self.assertIn("anthropic-version", transport.calls[0].headers)

    def test_anthropic_live_sse_shape_assembles_tool_input_usage_and_redacts_thinking(self) -> None:
        transport = RecordingTransport((
            {"type": "message_start", "message": {
                "id": "msg-live", "usage": {"input_tokens": 11, "cache_read_input_tokens": 3},
            }},
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "thinking", "thinking": ""}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "thinking_delta", "thinking": "private chain"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1,
             "content_block": {"type": "tool_use", "id": "tool-live",
                               "name": "runtime_probe", "input": {}}},
            {"type": "content_block_delta", "index": 1,
             "delta": {"type": "input_json_delta", "partial_json": '{"token":'}},
            {"type": "content_block_delta", "index": 1,
             "delta": {"type": "input_json_delta", "partial_json": '"LIVE_OK"}'}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "usage": {"output_tokens": 7}},
            {"type": "message_stop"},
        ))

        result = AnthropicMessagesAdapter(transport=transport, api_key="test").complete(
            ProviderRequest(model="claude-test", input=({"role": "user", "text": "probe"},)),
        )

        self.assertEqual("msg-live", result.response_id)
        self.assertEqual({"token": "LIVE_OK"}, result.tool_calls[0].arguments)
        self.assertEqual((11, 7, 3), (
            result.usage.input_tokens, result.usage.output_tokens, result.usage.cached_input_tokens,
        ))
        self.assertNotIn("private chain", json.dumps([
            {"type": event.type, "data": event.data} for event in result.events
        ]))

    def test_adapters_reject_missing_capability_before_transport(self) -> None:
        for adapter in (OpenAIResponsesAdapter(transport=RecordingTransport(()), api_key="test"),
                        AnthropicMessagesAdapter(transport=RecordingTransport(()), api_key="test")):
            with self.subTest(adapter=adapter.describe().name), self.assertRaises(Exception):
                adapter.complete(ProviderRequest(model="m", input=(), required_capabilities=frozenset({"video"})))
            self.assertEqual([], adapter.transport.calls)

    def test_universal_image_and_file_refs_map_to_both_provider_payloads(self) -> None:
        content = (
            {"type": "image", "media_type": "image/png", "data": "aGVsbG8="},
            {"type": "file", "media_type": "application/pdf", "data": "cGRm",
             "filename": "report.pdf"},
        )
        openai_transport = RecordingTransport(self._openai_terminal())
        anthropic_transport = RecordingTransport(self._anthropic_terminal())
        OpenAIResponsesAdapter(transport=openai_transport, api_key="test").complete(ProviderRequest(
            model="gpt-test", input=({"role": "user", "content": content},),
            modalities=("text", "image", "file"),
        ))
        AnthropicMessagesAdapter(transport=anthropic_transport, api_key="test").complete(ProviderRequest(
            model="claude-test", input=({"role": "user", "content": content},),
            modalities=("text", "image", "file"),
        ))

        openai_content = openai_transport.calls[0].json["input"][0]["content"]
        anthropic_content = anthropic_transport.calls[0].json["messages"][0]["content"]
        self.assertEqual("input_image", openai_content[0]["type"])
        self.assertEqual("data:image/png;base64,aGVsbG8=", openai_content[0]["image_url"])
        self.assertEqual("input_file", openai_content[1]["type"])
        self.assertEqual("report.pdf", openai_content[1]["filename"])
        self.assertEqual(
            {"type": "base64", "media_type": "image/png", "data": "aGVsbG8="},
            anthropic_content[0]["source"],
        )
        self.assertEqual("document", anthropic_content[1]["type"])
        self.assertEqual("report.pdf", anthropic_content[1]["title"])

    def test_audio_and_oversized_attachment_fail_before_transport(self) -> None:
        for adapter in (
            OpenAIResponsesAdapter(transport=RecordingTransport(self._openai_terminal()), api_key="test"),
            AnthropicMessagesAdapter(transport=RecordingTransport(self._anthropic_terminal()), api_key="test"),
        ):
            with self.subTest(provider=adapter.describe().name, case="audio"), self.assertRaisesRegex(
                Exception, "audio",
            ):
                adapter.complete(ProviderRequest(
                    model="m", input=({"role": "user", "content": ({
                        "type": "audio", "media_type": "audio/wav", "data": "AA==",
                    },)},),
                ))
            self.assertEqual([], adapter.transport.calls)

            with self.subTest(provider=adapter.describe().name, case="size"), self.assertRaisesRegex(
                Exception, "attachment",
            ):
                adapter.complete(ProviderRequest(
                    model="m", input=({"role": "user", "content": ({
                        "type": "image", "media_type": "image/png", "data": "aGVsbG8=",
                    },)},), modalities=("image",), metadata={"max_attachment_bytes": 2},
                ))
            self.assertEqual([], adapter.transport.calls)

    def test_reasoning_effort_and_usage_are_mapped_without_private_reasoning_text(self) -> None:
        openai_transport = RecordingTransport((
            {"type": "response.completed", "response": {"id": "resp", "usage": {
                "input_tokens": 3, "output_tokens": 5,
                "output_tokens_details": {"reasoning_tokens": 4},
            }}},
        ))
        anthropic_transport = RecordingTransport(self._anthropic_terminal())
        openai = OpenAIResponsesAdapter(transport=openai_transport, api_key="test").complete(ProviderRequest(
            model="gpt-test", input=({"role": "user", "text": "reason"},),
            reasoning={"effort": "high", "summary": "auto"},
        ))
        AnthropicMessagesAdapter(transport=anthropic_transport, api_key="test").complete(ProviderRequest(
            model="claude-test", input=({"role": "user", "text": "reason"},),
            reasoning={"effort": "high", "budget_tokens": 2048},
        ))

        self.assertEqual({"effort": "high", "summary": "auto"}, openai_transport.calls[0].json["reasoning"])
        self.assertEqual(4, openai.usage.reasoning_tokens)
        self.assertNotIn("reasoning_text", openai.text)
        anthropic_payload = anthropic_transport.calls[0].json
        self.assertEqual({"type": "enabled", "budget_tokens": 2048}, anthropic_payload["thinking"])
        self.assertEqual("high", anthropic_payload["output_config"]["effort"])

    def test_anthropic_prompt_cache_marks_requested_content(self) -> None:
        transport = RecordingTransport(self._anthropic_terminal())
        AnthropicMessagesAdapter(transport=transport, api_key="test").complete(ProviderRequest(
            model="claude-test", input=({"role": "user", "text": "cache me"},),
            cache={"messages": True},
        ))

        block = transport.calls[0].json["messages"][0]["content"][0]
        self.assertEqual({"type": "ephemeral"}, block["cache_control"])

    def test_explicit_tool_choice_maps_to_each_native_provider(self) -> None:
        tool = ({"name": "runtime_probe", "input_schema": {
            "type": "object", "properties": {"token": {"type": "string"}},
        }},)
        openai_transport = RecordingTransport(self._openai_terminal())
        anthropic_transport = RecordingTransport(self._anthropic_terminal())

        OpenAIResponsesAdapter(transport=openai_transport, api_key="test").complete(ProviderRequest(
            model="gpt-test", input=({"role": "user", "text": "probe"},), tools=tool,
            metadata={"tool_choice": "runtime_probe"},
        ))
        AnthropicMessagesAdapter(transport=anthropic_transport, api_key="test").complete(ProviderRequest(
            model="claude-test", input=({"role": "user", "text": "probe"},), tools=tool,
            metadata={"tool_choice": "runtime_probe"},
        ))

        self.assertEqual(
            {"type": "function", "name": "runtime_probe"},
            openai_transport.calls[0].json["tool_choice"],
        )
        self.assertEqual(
            {"type": "tool", "name": "runtime_probe"},
            anthropic_transport.calls[0].json["tool_choice"],
        )


if __name__ == "__main__":
    unittest.main()
