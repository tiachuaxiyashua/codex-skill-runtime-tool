from __future__ import annotations

import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from runtime.services.plugin_packages import PluginPackageError, PluginPackageManager
from runtime.state.database import StateDatabase


class PluginPackageMaterializationTests(unittest.TestCase):
    def test_directory_install_upgrade_rollback_uninstall_and_reconcile(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            first = _plugin(root / "source-v1", version="1.0.0", body="first")
            second = _plugin(root / "source-v2", version="2.0.0", body="second")
            manager = PluginPackageManager(StateDatabase(root / "state"), root / "state")

            installed = manager.install(first)
            manager.enable("fixture")
            upgraded = manager.upgrade("fixture", second)
            rolled_back = manager.rollback("fixture")
            active_path = manager.active_package("fixture")
            pointer_path = manager.active_pointer_path("fixture")
            pointer_path.write_text("{}", encoding="utf-8")

            restarted = PluginPackageManager(StateDatabase(root / "state"), root / "state")
            reconciled = restarted.reconcile("fixture")
            uninstalled = restarted.uninstall("fixture")
            self.assertEqual("1.0.0", installed.version)
            self.assertEqual("2.0.0", upgraded.version)
            self.assertEqual("1.0.0", rolled_back.version)
            self.assertEqual("first", (active_path / "payload.txt").read_text(encoding="utf-8"))
            self.assertEqual(active_path, reconciled)
            self.assertEqual("UNINSTALLED", uninstalled.status)
            self.assertFalse(pointer_path.exists())
            self.assertTrue(active_path.is_dir(), "immutable package remains available for audit/rollback export")

    def test_zip_install_is_content_addressed_and_rejects_traversal_without_state_change(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            source = _plugin(root / "zip-source", version="1.0.0", body="zip")
            archive = root / "fixture.zip"
            with zipfile.ZipFile(archive, "w") as handle:
                for path in sorted(source.rglob("*")):
                    if path.is_file():
                        handle.write(path, Path("fixture") / path.relative_to(source))
            manager = PluginPackageManager(StateDatabase(root / "state"), root / "state")

            first = manager.install(archive)
            first_path = manager.package_path(first.digest)
            manager.uninstall("fixture")
            second = manager.install(archive)

            malicious = root / "malicious.zip"
            with zipfile.ZipFile(malicious, "w") as handle:
                handle.writestr("../escaped.txt", "escape")
                handle.writestr(".claude-plugin/plugin.json", json.dumps({
                    "name": "fixture", "version": "3.0.0",
                }))
            with self.assertRaisesRegex(PluginPackageError, "unsafe archive member"):
                manager.upgrade("fixture", malicious)
            self.assertEqual(first.digest, second.digest)
            self.assertEqual(first_path, manager.package_path(second.digest))
            self.assertFalse((root / "escaped.txt").exists())
            self.assertEqual("1.0.0", manager.lifecycle.get("fixture").version)

    def test_invalid_or_mismatched_manifest_never_activates(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            manager = PluginPackageManager(StateDatabase(root / "state"), root / "state")
            invalid = root / "invalid"
            invalid.mkdir()
            (invalid / "file.txt").write_text("not a plugin", encoding="utf-8")
            mismatch = _plugin(root / "mismatch", version="1.0.0", body="bad")

            with self.assertRaisesRegex(PluginPackageError, "plugin manifest"):
                manager.install(invalid)
            with self.assertRaisesRegex(PluginPackageError, "manifest name"):
                manager.install(mismatch, expected_name="other")
            self.assertEqual((), manager.list_materializations())

    def test_directory_symlink_and_manifest_dependency_are_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            manager = PluginPackageManager(StateDatabase(root / "state"), root / "state")
            linked = _plugin(root / "linked", version="1.0.0", body="linked")
            outside = root / "outside.txt"
            outside.write_text("outside", encoding="utf-8")
            try:
                (linked / "external.txt").symlink_to(outside)
            except OSError:
                self.skipTest("filesystem does not support symlinks")
            with self.assertRaisesRegex(PluginPackageError, "symlink"):
                manager.install(linked)

            dependent = _plugin(root / "dependent", version="1.0.0", body="dependent")
            manifest = dependent / ".claude-plugin" / "plugin.json"
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            payload["dependencies"] = ["base"]
            manifest.write_text(json.dumps(payload), encoding="utf-8")
            manager.install(dependent)
            with self.assertRaisesRegex(Exception, "base"):
                manager.enable("fixture")

            status = manager.status("fixture")
            self.assertEqual("1.0.0", status.version)

    def test_concurrent_install_of_identical_package_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            source = _plugin(root / "source", version="1.0.0", body="same")
            state = root / "state"
            barrier = threading.Barrier(2)
            outcomes = []

            def install() -> None:
                manager = PluginPackageManager(StateDatabase(state), state)
                barrier.wait(timeout=5)
                try:
                    outcomes.append(("ok", manager.install(source)))
                except Exception as exc:
                    outcomes.append(("error", exc))

            workers = [threading.Thread(target=install) for _ in range(2)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=10)

            self.assertTrue(all(not worker.is_alive() for worker in workers))
            self.assertEqual(["ok", "ok"], sorted(item[0] for item in outcomes))
            self.assertEqual(1, len({item[1].digest for item in outcomes}))
            manager = PluginPackageManager(StateDatabase(state), state)
            self.assertEqual("1.0.0", manager.status("fixture").version)
            self.assertEqual(1, len(manager.list_materializations()))


def _plugin(root: Path, *, version: str, body: str) -> Path:
    manifest = root / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({
        "name": "fixture", "version": version, "description": "fixture", "skills": ["./"],
    }), encoding="utf-8")
    (root / "SKILL.md").write_text(
        "---\nname: fixture\ndescription: fixture\n---\nRun fixture.\n", encoding="utf-8",
    )
    (root / "payload.txt").write_text(body, encoding="utf-8")
    return root


if __name__ == "__main__":
    unittest.main()
