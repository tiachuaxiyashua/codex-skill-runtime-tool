from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.frontmatter import MarkdownDocument
from runtime.prompts import render_markdown_body


class CommandConformanceTests(unittest.TestCase):
    def test_quoted_indexed_and_missing_arguments_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            document = MarkdownDocument(
                path=root / "command.md", metadata={"argument-hint": "first second"},
                body="one=$1 two=$2 indexed=$ARGUMENTS[0] missing=$3 all=$ARGUMENTS", raw="",
            )

            rendered = render_markdown_body(
                document=document, arguments='"alpha beta" gamma', project_root=root,
            )

        self.assertEqual(
            "one=alpha beta two=gamma indexed=alpha beta missing= all=\"alpha beta\" gamma",
            rendered,
        )


if __name__ == "__main__":
    unittest.main()
