from __future__ import annotations

import sys
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.ports import (
    AdapterCategory,
    AdapterDescriptor,
    FormatAdapter,
    HostAdapter,
    ModelProviderAdapter,
    ToolProviderAdapter,
)
from runtime.catalog.registry import AdapterRegistrationError, AdapterRegistry
from runtime.ir.models import WorkflowSpec


class FakeFormatAdapter:
    def describe(self):
        return AdapterDescriptor(AdapterCategory.FORMAT, "fixture-format", "1", frozenset({"skill"}))

    def compile(self, inputs):
        return (WorkflowSpec(name="fixture"),)


class FakeModelProvider:
    def describe(self):
        return AdapterDescriptor(AdapterCategory.MODEL_PROVIDER, "fixture-model", "1", frozenset({"text"}))

    def complete(self, request):
        return {"text": "ok"}


class FakeHostAdapter:
    def describe(self):
        return AdapterDescriptor(AdapterCategory.HOST, "fixture-host", "1", frozenset({"resume"}))

    def capabilities(self): return object()
    def start(self, configuration): return object()
    def resume(self, session): return session
    def fork(self, session): return session
    def turn(self, session, request): return object()
    def steer(self, session, native_turn_id, text): return object()
    def interrupt(self, session, native_turn_id): return None


class FakeToolProvider:
    def describe(self):
        return AdapterDescriptor(AdapterCategory.TOOL_PROVIDER, "fixture-tools", "1", frozenset({"shell"}))

    def list_tools(self): return ()
    def health(self): return {"status": "ready"}
    def execute(self, name, arguments, context): return {"status": "success"}


class AdapterPortTests(unittest.TestCase):
    def test_public_adapter_packages_export_phase_one_adapters(self) -> None:
        from runtime.adapters.hosts import (
            ClaudeCodeHostAdapter,
            CodexAppServerHostAdapter,
            StandaloneHostAdapter,
        )
        from runtime.adapters.providers import AnthropicMessagesAdapter, OpenAIResponsesAdapter

        self.assertEqual("OpenAIResponsesAdapter", OpenAIResponsesAdapter.__name__)
        self.assertEqual("AnthropicMessagesAdapter", AnthropicMessagesAdapter.__name__)
        self.assertEqual("CodexAppServerHostAdapter", CodexAppServerHostAdapter.__name__)
        self.assertEqual("ClaudeCodeHostAdapter", ClaudeCodeHostAdapter.__name__)
        self.assertEqual("StandaloneHostAdapter", StandaloneHostAdapter.__name__)

    def test_protocols_and_registry_cover_all_four_categories(self) -> None:
        adapters = (FakeFormatAdapter(), FakeModelProvider(), FakeHostAdapter(), FakeToolProvider())
        protocols = (FormatAdapter, ModelProviderAdapter, HostAdapter, ToolProviderAdapter)
        registry = AdapterRegistry()

        for adapter, protocol in zip(adapters, protocols):
            self.assertIsInstance(adapter, protocol)
            registry.register(adapter)

        self.assertEqual(
            ("fixture-format",),
            registry.names(AdapterCategory.FORMAT),
        )
        self.assertEqual("fixture-model", registry.get(AdapterCategory.MODEL_PROVIDER, "fixture-model").describe().name)
        self.assertEqual(frozenset({"resume"}), registry.descriptor(AdapterCategory.HOST, "fixture-host").capabilities)
        self.assertEqual(4, len(registry.descriptors()))

    def test_duplicate_name_is_rejected_without_replacement(self) -> None:
        registry = AdapterRegistry()
        original = FakeFormatAdapter()
        registry.register(original)

        with self.assertRaisesRegex(AdapterRegistrationError, r"duplicate.*fixture-format"):
            registry.register(FakeFormatAdapter())

        self.assertIs(original, registry.get(AdapterCategory.FORMAT, "fixture-format"))

    def test_category_mismatch_is_rejected(self) -> None:
        registry = AdapterRegistry()

        with self.assertRaisesRegex(AdapterRegistrationError, r"does not satisfy.*format"):
            registry.register(FakeModelProvider(), category=AdapterCategory.FORMAT)

    def test_phase_one_builtin_provider_and_host_adapters_satisfy_registry(self) -> None:
        from runtime.adapters.hosts import ClaudeCodeHostAdapter, CodexAppServerHostAdapter, StandaloneHostAdapter
        from runtime.adapters.providers import AnthropicMessagesAdapter, OpenAIResponsesAdapter

        class Transport:
            def stream(self, request): return iter(())

        class Rpc:
            def request(self, method, params): return {}

        openai = OpenAIResponsesAdapter(transport=Transport(), api_key="test")
        adapters = (
            openai,
            AnthropicMessagesAdapter(transport=Transport(), api_key="test"),
            ClaudeCodeHostAdapter(),
            CodexAppServerHostAdapter(rpc=Rpc()),
            StandaloneHostAdapter(provider=openai, model="test"),
        )
        registry = AdapterRegistry()

        for adapter in adapters:
            registry.register(adapter)

        self.assertEqual(("anthropic-messages", "openai-responses"),
                         registry.names(AdapterCategory.MODEL_PROVIDER))
        self.assertEqual(("claude-code", "codex-app-server", "standalone"),
                         registry.names(AdapterCategory.HOST))


if __name__ == "__main__":
    unittest.main()
