from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runtime.services.async_hooks import AsyncHookService
from runtime.services.plugin_lifecycle import (
    PluginAuthorizationError,
    PluginDependencyError,
    PluginLifecycleService,
)
from runtime.state.database import StateDatabase
from runtime.state.leases import LeaseConflict


class PluginAndAsyncHookServiceTests(unittest.TestCase):
    def test_plugin_upgrade_rollback_and_authorization_survive_restart(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            service = PluginLifecycleService(database)
            service.install("base", "1.0.0", digest="base-v1", source={"path": "plugins/base"})
            service.enable("base")
            service.install(
                "app", "1.0.0", digest="app-v1", source={"path": "plugins/app"},
                dependencies=("base",), authorizations=("calendar",),
            )
            with self.assertRaises(PluginAuthorizationError):
                service.enable("app")
            service.set_authorization("app", "calendar", "AUTHORIZED")
            service.enable("app")
            service.upgrade("app", "2.0.0", digest="app-v2", source={"path": "plugins/app-v2"})

            restarted = PluginLifecycleService(StateDatabase(Path(raw_tmp)))
            rolled_back = restarted.rollback("app")
            restarted.disable("app")
            restarted.disable("base")
            with self.assertRaises(PluginDependencyError):
                restarted.enable("app")
            restarted.enable("base")
            restarted.enable("app")
            uninstalled = restarted.uninstall("app")
            events = restarted.events("app")

        self.assertEqual("1.0.0", rolled_back.version)
        self.assertTrue(rolled_back.enabled)
        self.assertEqual("UNINSTALLED", uninstalled.status)
        self.assertEqual(
            ("INSTALL", "AUTHORIZATION", "ENABLE", "UPGRADE", "ROLLBACK", "DISABLE", "ENABLE", "UNINSTALL"),
            tuple(event.action for event in events),
        )

    def test_async_hook_is_idempotent_recoverable_and_cancel_wins(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            service = AsyncHookService(database)
            first = service.dispatch(
                "AfterToolUse", event_id="event-1", correlation_id="turn-1",
                payload={"tool": "read_file"}, idempotency_key="hook:event-1",
            )
            duplicate = service.dispatch(
                "AfterToolUse", event_id="event-1", correlation_id="turn-1",
                payload={"tool": "ignored"}, idempotency_key="hook:event-1",
            )
            claim = service.claim(first.id, "worker-a", ttl_seconds=30)
            cancelled = service.cancel(first.id, reason="turn cancelled")
            with self.assertRaises(KeyError):
                service.leases.get(f"async-hook:{first.id}")
            with self.assertRaises(LeaseConflict):
                service.complete(first.id, "worker-a", claim.fencing_token, {"late": True})

            second = service.dispatch(
                "Stop", event_id="event-2", correlation_id="session-1",
                payload={}, idempotency_key="hook:event-2",
            )
            service.claim(second.id, "dead-worker", ttl_seconds=30)
            with database.transaction(write=True) as connection:
                connection.execute(
                    "UPDATE leases SET expires_at=0 WHERE resource=?", (f"async-hook:{second.id}",),
                )
            restarted = AsyncHookService(StateDatabase(Path(raw_tmp)))
            recovered = restarted.recover_expired()
            replacement = restarted.claim(second.id, "worker-b", ttl_seconds=30)
            completed = restarted.complete(
                second.id, "worker-b", replacement.fencing_token, {"decision": "allow"},
            )

        self.assertEqual(first.id, duplicate.id)
        self.assertEqual("CANCELLED", cancelled.status)
        self.assertEqual((second.id,), recovered)
        self.assertGreater(replacement.fencing_token, claim.fencing_token)
        self.assertEqual("SUCCESS", completed.status)
        self.assertEqual("session-1", completed.correlation_id)

    def test_enabled_reverse_dependency_blocks_disable_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = PluginLifecycleService(StateDatabase(Path(raw_tmp)))
            service.install("base", "1", digest="base", source={})
            service.enable("base")
            service.install("app", "1", digest="app", source={}, dependencies=("base",))
            service.enable("app")

            with self.assertRaisesRegex(PluginDependencyError, "app"):
                service.disable("base")
            with self.assertRaisesRegex(PluginDependencyError, "app"):
                service.uninstall("base")
            self.assertTrue(service.get("base").enabled)

    def test_upgrade_and_rollback_validate_only_current_package_requirements(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = PluginLifecycleService(StateDatabase(Path(raw_tmp)))
            service.install(
                "app", "1", digest="v1", source={}, authorizations=("calendar",),
            )
            service.set_authorization("app", "calendar", "AUTHORIZED")
            service.enable("app")

            with self.assertRaisesRegex(PluginDependencyError, "missing-base"):
                service.upgrade(
                    "app", "2", digest="v2", source={},
                    dependencies=("missing-base",), authorizations=("drive",),
                )
            self.assertEqual("1", service.get("app").version)

            service.disable("app")
            service.upgrade(
                "app", "2", digest="v2", source={}, authorizations=("drive",),
            )
            with self.assertRaisesRegex(PluginAuthorizationError, "drive"):
                service.enable("app")
            rolled_back = service.rollback("app")
            enabled = service.enable("app")

        self.assertEqual("1", rolled_back.version)
        self.assertTrue(enabled.enabled)

    def test_enabled_rollback_rejects_unavailable_previous_dependency(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = PluginLifecycleService(StateDatabase(Path(raw_tmp)))
            service.install("base", "1", digest="base", source={})
            service.enable("base")
            service.install("app", "1", digest="v1", source={}, dependencies=("base",))
            service.enable("app")
            service.disable("app")
            service.upgrade("app", "2", digest="v2", source={}, dependencies=())
            service.enable("app")
            service.disable("base")

            with self.assertRaisesRegex(PluginDependencyError, "base"):
                service.rollback("app")
            self.assertEqual("2", service.get("app").version)

    def test_uninstalled_plugin_can_be_reinstalled_without_losing_history(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            service = PluginLifecycleService(StateDatabase(Path(raw_tmp)))
            service.install("app", "1", digest="v1", source={"path": "v1"})
            service.uninstall("app")
            reinstalled = service.install("app", "2", digest="v2", source={"path": "v2"})
            events = service.events("app")

        self.assertEqual("2", reinstalled.version)
        self.assertEqual("INSTALLED", reinstalled.status)
        self.assertEqual(("INSTALL", "UNINSTALL", "INSTALL"), tuple(item.action for item in events))


if __name__ == "__main__":
    unittest.main()
