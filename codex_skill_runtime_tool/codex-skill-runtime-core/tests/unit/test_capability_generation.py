from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
GENERATOR_MODULE = PROJECT_ROOT / "scripts" / "generate_capability_docs.py"


def load_generator_module():
    spec = importlib.util.spec_from_file_location("generate_capability_docs", GENERATOR_MODULE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {GENERATOR_MODULE}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CapabilityGenerationTests(unittest.TestCase):
    def test_repository_generated_views_are_current(self) -> None:
        generator = load_generator_module()

        drift = generator.check_generated_views(PROJECT_ROOT)

        self.assertEqual([], drift)

    def test_check_reports_html_payload_drift(self) -> None:
        generator = load_generator_module()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "capabilities").mkdir()
            (root / "docs").mkdir()
            (root / "capabilities" / "catalog.yaml").write_text(
                (PROJECT_ROOT / "capabilities" / "catalog.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (root / "claude-codex-mechanism-map.html").write_text(
                "<script>const capabilities = [\n// CAPABILITY_DATA_START\n// CAPABILITY_DATA_END\n];</script>",
                encoding="utf-8",
            )
            (root / "docs" / "UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md").write_text(
                "<!-- CAPABILITY_SUMMARY_START -->\nold\n<!-- CAPABILITY_SUMMARY_END -->\n",
                encoding="utf-8",
            )

            drift = generator.check_generated_views(root)

        self.assertTrue(any("claude-codex-mechanism-map.html" in item for item in drift))

    def test_rendered_payload_preserves_all_catalog_ids(self) -> None:
        generator = load_generator_module()
        catalog = generator.load_catalog(PROJECT_ROOT / "capabilities" / "catalog.yaml")

        payload = generator.render_html_payload(catalog)

        self.assertEqual(158, payload.count("      C('"))
        self.assertIn("C('KRN-01'", payload)
        self.assertIn("C('SEC-04'", payload)

    def test_version_profiles_are_materialized_as_files(self) -> None:
        generator = load_generator_module()
        catalog = generator.load_catalog(PROJECT_ROOT / "capabilities" / "catalog.yaml")

        expected = generator.render_version_profiles(catalog)

        versions_dir = PROJECT_ROOT / "capabilities" / "versions"
        actual = {path.name: path.read_text(encoding="utf-8") for path in versions_dir.glob("*.yaml")}
        self.assertEqual(expected, actual)


if __name__ == "__main__":
    unittest.main()
