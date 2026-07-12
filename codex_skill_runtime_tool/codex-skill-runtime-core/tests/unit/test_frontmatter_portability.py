from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from runtime.frontmatter import parse_frontmatter


CORE_ROOT = Path(__file__).resolve().parents[2]


class FrontmatterPortabilityTests(unittest.TestCase):
    def test_package_declares_production_yaml_parser_dependency(self) -> None:
        setup = (CORE_ROOT / "setup.cfg").read_text(encoding="utf-8")

        self.assertIn("install_requires", setup)
        self.assertIn("PyYAML", setup)

    def test_fallback_keeps_unquoted_comma_scalar_as_string(self) -> None:
        raw = "---\nname: review\ndescription: Readability, testing, and error handling\n---\nBody\n"

        with patch.dict(sys.modules, {"yaml": None}):
            metadata, body = parse_frontmatter(raw)

        self.assertEqual("Readability, testing, and error handling", metadata["description"])
        self.assertEqual("Body\n", body)


if __name__ == "__main__":
    unittest.main()
