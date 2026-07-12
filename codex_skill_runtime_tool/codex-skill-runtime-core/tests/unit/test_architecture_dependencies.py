from __future__ import annotations

import ast
import unittest
from pathlib import Path


RUNTIME_ROOT = Path(__file__).resolve().parents[2] / "runtime"
KERNEL_PATHS = (RUNTIME_ROOT / "ir", RUNTIME_ROOT / "catalog", RUNTIME_ROOT / "adapters" / "ports.py")
BANNED_ROOTS = {"anthropic", "claude", "codex", "openai"}


class ArchitectureDependencyTests(unittest.TestCase):
    def test_kernel_packages_exist_and_do_not_import_vendor_modules(self) -> None:
        files = []
        for path in KERNEL_PATHS:
            self.assertTrue(path.exists(), f"missing kernel path: {path.relative_to(RUNTIME_ROOT)}")
            files.extend(path.rglob("*.py") if path.is_dir() else (path,))

        violations = []
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                for name in names:
                    if name.split(".", 1)[0].lower() in BANNED_ROOTS:
                        violations.append(f"{path.relative_to(RUNTIME_ROOT)}:{node.lineno}: {name}")

        self.assertEqual([], violations)


if __name__ == "__main__":
    unittest.main()
