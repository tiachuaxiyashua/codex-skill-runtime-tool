from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runtime.adapters.hosts.base import HostCapabilities
from runtime.adapters.providers.base import ProviderRequest
from runtime.adapters.providers.router import ProviderCandidate
from runtime.orchestration.channels import ChannelService
from runtime.services.approvals import ApprovalService
from runtime.services.host_capabilities import HostCapabilityService
from runtime.services.session_lifecycle import SessionLifecycleService
from runtime.services.session_migration import SessionMigrationService
from runtime.services.async_hooks import AsyncHookService
from runtime.services.plugin_lifecycle import PluginLifecycleService
from runtime.services.plugin_packages import PluginPackageManager
from runtime.services.decision_inbox import DecisionInboxService
from runtime.services.memory_scopes import MemoryScopeService
from runtime.services.observability import ObservabilityService
from runtime.services.session_entities import SessionEntityService
from runtime.services.context_catalog import ContextCatalog
from runtime.services.large_results import LargeResultStore
from runtime.services.model_catalog import ModelCapabilityCatalog
from runtime.services.workspace_dependencies import WorkspaceDependencyResolver
from runtime.adapters.tools.mcp.apps import McpAppsBridge
from runtime.composition import build_runtime_composition
from runtime.state.database import StateDatabase
from runtime.state.repository import StateRepository


class FakeHost:
    def __init__(self, name, capabilities):
        self.name = name
        self.values = frozenset(capabilities)

    def capabilities(self):
        return HostCapabilities(self.name, "1", self.values)


class PhaseOneClosureTests(unittest.TestCase):
    def test_production_composition_exposes_capability_routing_and_session_services(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            composition = build_runtime_composition(
                workspace=root,
                state_root=root / "state",
                host_name="standalone-openai",
                model="model",
                codex_env={"OPENAI_API_KEY": "fixture"},
            )
            try:
                snapshot = composition.host_capabilities.snapshot()
                selected = composition.provider_router.select(
                    ProviderRequest(
                        model="model", input=({"role": "user", "text": "run"},),
                        required_capabilities=frozenset({"tools"}),
                    ),
                    composition.provider_candidates,
                    preferred="openai-responses",
                )
            finally:
                composition.close()

        self.assertEqual("standalone", snapshot.hosts[0].name)
        self.assertEqual("openai-responses", selected.name)
        self.assertIsInstance(composition.session_migrations, SessionMigrationService)
        self.assertIsInstance(composition.session_lifecycle, SessionLifecycleService)
        self.assertIsInstance(composition.plugin_lifecycle, PluginLifecycleService)
        self.assertIsInstance(composition.plugin_packages, PluginPackageManager)
        self.assertIs(composition.plugin_packages.lifecycle.database, composition.plugin_lifecycle.database)
        self.assertIsInstance(composition.async_hooks, AsyncHookService)
        self.assertIsInstance(composition.mcp_apps, McpAppsBridge)
        self.assertIsInstance(composition.decision_inbox, DecisionInboxService)
        self.assertIsInstance(composition.approvals, ApprovalService)
        self.assertIsInstance(composition.memory_scopes, MemoryScopeService)
        self.assertIs(composition.decision_inbox.database, composition.memory_scopes.database)
        self.assertIsInstance(composition.observability, ObservabilityService)
        self.assertIsInstance(composition.session_entities, SessionEntityService)
        self.assertIsInstance(composition.context_catalog, ContextCatalog)
        self.assertIsInstance(composition.large_results, LargeResultStore)
        self.assertIsInstance(composition.model_catalog, ModelCapabilityCatalog)
        self.assertIsInstance(composition.workspace_dependencies, WorkspaceDependencyResolver)
        self.assertTrue(callable(composition.computer_tool_provider))
        self.assertTrue(composition.model_catalog.snapshot().models)
        self.assertFalse(composition.mcp_apps.ui_capable)
        mcp_provider = composition.mcp_tool_provider(type("Mcp", (), {"list_tools": lambda self: ()})())
        self.assertIs(mcp_provider.apps, composition.mcp_apps)

    def test_production_composition_accepts_host_default_model(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            composition = build_runtime_composition(
                workspace=root, state_root=root / "state",
                host_name="codex-app-server", model=None,
                recover_async_hooks=False,
            )
            try:
                models = composition.model_catalog.snapshot().models
            finally:
                composition.close()
        self.assertTrue(models)
        self.assertTrue(all(item.model == "<host-default>" for item in models))

    def test_host_capability_snapshot_and_provider_route_are_observable(self) -> None:
        service = HostCapabilityService({
            "codex": FakeHost("codex", {"turn", "steer", "browser"}),
            "claude": FakeHost("claude", {"turn", "resume"}),
            "standalone": FakeHost("standalone", {"turn", "resume"}),
        })
        snapshot = service.snapshot()
        request = ProviderRequest(
            model="model", input=({"role": "user", "text": "inspect"},),
            required_capabilities=frozenset({"tools"}),
        )
        route = service.route_provider(request, (
            ProviderCandidate("openai", frozenset({"text", "tools"}), 1, 20),
            ProviderCandidate("anthropic", frozenset({"text", "tools"}), 1, 10),
        ))

        self.assertEqual(("claude", "codex", "standalone"), tuple(item.name for item in snapshot.hosts))
        self.assertEqual(("turn",), snapshot.common_capabilities)
        self.assertEqual("anthropic", route.name)
        self.assertTrue(snapshot.snapshot_hash)

    def test_session_migration_preflights_capabilities_and_rolls_back_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            repository = StateRepository(database)
            repository.upsert_session(
                "session", label="work", status="done",
                metadata={"provider": "openai", "component_hash": "old", "required_capabilities": ["tools"]},
            )
            service = SessionMigrationService(database)

            with self.assertRaisesRegex(ValueError, "missing target capabilities"):
                service.migrate(
                    "session", provider="anthropic", component_hash="new",
                    target_capabilities=frozenset({"text"}),
                )
            migrated = service.migrate(
                "session", provider="anthropic", component_hash="new",
                target_capabilities=frozenset({"text", "tools"}),
            )
            rolled_back = service.rollback("session", migrated.migration_id)

        self.assertEqual("anthropic", migrated.metadata["provider"])
        self.assertEqual("new", migrated.metadata["component_hash"])
        self.assertEqual("openai", rolled_back.metadata["provider"])
        self.assertEqual("old", rolled_back.metadata["component_hash"])

    def test_sequential_session_migrations_can_roll_back_each_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            repository = StateRepository(database)
            repository.upsert_session(
                "session", label="work", status="done",
                metadata={"provider": "openai", "component_hash": "v1", "required_capabilities": []},
            )
            service = SessionMigrationService(database)
            first = service.migrate("session", provider="anthropic", component_hash="v2", target_capabilities=frozenset())
            second = service.migrate("session", provider="openai", component_hash="v3", target_capabilities=frozenset())

            restored_second = service.rollback("session", second.migration_id)
            restored_first = service.rollback("session", first.migration_id)

        self.assertEqual("v2", restored_second.metadata["component_hash"])
        self.assertEqual("v1", restored_first.metadata["component_hash"])

    def test_channel_routes_deduplicated_event_to_active_session(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            repository = StateRepository(database)
            repository.upsert_session("session", label="active", status="running")
            channels = ChannelService(database)
            channel = channels.create(
                "webhook", identity={"tenant": "t", "session_id": "session"}, pairing={"senders": ["alice"]},
            )

            channels.ingest(channel.id, event_id="event-1", sender="alice", payload={"text": "hello"})
            channels.ingest(channel.id, event_id="event-1", sender="alice", payload={"text": "changed"})
            events = repository.list_events("session")

        routed = [item for item in events if item["type"] == "channel.event"]
        self.assertEqual(1, len(routed))
        self.assertEqual("hello", routed[0]["payload"]["payload"]["text"])

    def test_session_archive_restore_and_soft_delete_preserve_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            repository = StateRepository(database)
            repository.upsert_session("session", label="work", status="done", metadata={"owner": "user"})
            lifecycle = SessionLifecycleService(database)

            archived = lifecycle.archive("session")
            restored = lifecycle.restore("session")
            deleted = lifecycle.soft_delete("session")

        self.assertEqual("archived", archived["status"])
        self.assertEqual("done", restored["status"])
        self.assertEqual("deleted", deleted["status"])
        self.assertEqual("user", deleted["metadata"]["owner"])


if __name__ == "__main__":
    unittest.main()
