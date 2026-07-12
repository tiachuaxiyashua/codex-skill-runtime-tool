from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CORE_ROOT = Path(__file__).resolve().parents[2]


class PluginCliLifecycleTests(unittest.TestCase):
    def test_cli_installs_enables_upgrades_rolls_back_and_uninstalls_materialized_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            state = root / "state"
            v1 = _plugin(root / "v1", "1.0.0", "one")
            v2 = _plugin(root / "v2", "2.0.0", "two")
            base = [
                sys.executable, str(CORE_ROOT / "core_cli.py"), "--root", str(root),
                "--target-workspace", str(root), "--runtime-state-root", str(state), "--dry-run",
            ]

            installed = _run(base, "plugin", "install", str(v1))
            enabled = _run(base, "plugin", "enable", "fixture")
            discovered = _run(base, "inspect")
            upgraded = _run(base, "plugin", "upgrade", "fixture", "--source", str(v2))
            rolled_back = _run(base, "plugin", "rollback", "fixture")
            status = _run(base, "plugin", "status", "fixture")
            payload_text = (Path(status["plugin"]["package_path"]) / "payload.txt").read_text(encoding="utf-8")
            uninstalled = _run(base, "plugin", "uninstall", "fixture")

        self.assertEqual("1.0.0", installed["plugin"]["version"])
        self.assertTrue(enabled["plugin"]["enabled"])
        self.assertIn("fixture:fixture", discovered["skills"])
        self.assertTrue(any(item["name"] == "fixture" for item in discovered["plugins"]))
        self.assertEqual("2.0.0", upgraded["plugin"]["version"])
        self.assertEqual("1.0.0", rolled_back["plugin"]["version"])
        self.assertEqual("one", payload_text)
        self.assertEqual("UNINSTALLED", uninstalled["plugin"]["status"])


def _run(base, *arguments):
    result = subprocess.run([*base, *arguments], text=True, capture_output=True, timeout=20)
    if result.returncode != 0:
        raise AssertionError(result.stdout + result.stderr)
    return json.loads(result.stdout)


def _plugin(root: Path, version: str, body: str) -> Path:
    manifest = root / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({
        "name": "fixture", "version": version, "description": "fixture", "skills": ["./"],
    }), encoding="utf-8")
    (root / "SKILL.md").write_text(
        "---\nname: fixture\ndescription: fixture\n---\nRun.\n", encoding="utf-8",
    )
    (root / "payload.txt").write_text(body, encoding="utf-8")
    return root


if __name__ == "__main__":
    unittest.main()
