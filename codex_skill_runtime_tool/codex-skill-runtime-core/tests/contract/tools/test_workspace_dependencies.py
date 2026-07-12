from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.services.workspace_dependencies import WorkspaceDependencyResolver


class WorkspaceDependencyResolverTests(unittest.TestCase):
    def test_missing_dependency_is_explicit(self) -> None:
        resolver = WorkspaceDependencyResolver(env={"PATH": ""}, version_runner=lambda _: (127, "missing"))

        report = resolver.resolve("playwright")

        self.assertEqual("MISSING", report.status)
        self.assertIsNone(report.selected)
        self.assertEqual((), report.candidates)

    def test_multiple_path_versions_are_reported_and_highest_is_selected(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            first = self._executable(root / "first" / "playwright")
            second = self._executable(root / "second" / "playwright")
            versions = {str(first): "Version 1.40.0", str(second): "Version 1.61.0"}
            resolver = WorkspaceDependencyResolver(
                env={"PATH": os.pathsep.join((str(first.parent), str(second.parent)))},
                version_runner=lambda command: (0, versions[command[0]]),
            )

            report = resolver.resolve("playwright", minimum_version="1.50.0")

        self.assertEqual("READY", report.status)
        self.assertEqual("1.61.0", report.selected.version)
        self.assertEqual(("1.40.0", "1.61.0"), tuple(item.version for item in report.candidates))
        self.assertEqual("PATH", report.selected.source)

    def test_manifest_candidate_works_without_path_and_keeps_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            executable = self._executable(Path(raw_tmp) / "bundled-node")
            manifest = json.dumps({
                "node": [{"path": str(executable), "version": "22.22.3", "source": "codex-app"}],
            })
            resolver = WorkspaceDependencyResolver(
                env={"PATH": "", "SKILL_RUNTIME_WORKSPACE_DEPENDENCIES": manifest},
                version_runner=lambda _: (0, "v22.22.3"),
            )

            report = resolver.resolve("node", minimum_version="20")

        self.assertEqual("READY", report.status)
        self.assertEqual("codex-app", report.selected.source)
        self.assertEqual("22.22.3", report.selected.version)

    @staticmethod
    def _executable(path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path.resolve()


if __name__ == "__main__":
    unittest.main()
