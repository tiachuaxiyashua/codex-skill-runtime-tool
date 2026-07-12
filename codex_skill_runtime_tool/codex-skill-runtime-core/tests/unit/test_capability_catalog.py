from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
CATALOG_MODULE = PROJECT_ROOT / "scripts" / "capability_catalog.py"


def load_catalog_module():
    spec = importlib.util.spec_from_file_location("capability_catalog", CATALOG_MODULE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {CATALOG_MODULE}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CapabilityCatalogTests(unittest.TestCase):
    def test_repository_catalog_is_complete_and_preserves_legacy_ids(self) -> None:
        catalog_module = load_catalog_module()
        catalog = catalog_module.load_catalog(PROJECT_ROOT / "capabilities" / "catalog.yaml")
        errors = catalog_module.validate_catalog(catalog, project_root=PROJECT_ROOT)

        self.assertEqual([], errors)
        capabilities = catalog["capabilities"]
        self.assertEqual(158, len(capabilities))
        self.assertEqual(158, len({entry["id"] for entry in capabilities}))
        self.assertFalse(any("SKILL.json" in json.dumps(entry) for entry in capabilities))
        self.assertTrue(
            any("agents/openai.yaml" in json.dumps(entry) for entry in capabilities)
        )
        self.assertFalse(any(
            evidence.startswith("file:") and "/test-results/" in evidence
            for entry in capabilities
            for evidence in entry["evidence"]
        ))

    def test_duplicate_id_and_unknown_dependency_are_reported_together(self) -> None:
        catalog_module = load_catalog_module()
        catalog = minimal_catalog()
        duplicate = dict(catalog["capabilities"][0])
        duplicate["dependencies"] = ["UNKNOWN-99"]
        catalog["capabilities"].append(duplicate)

        errors = catalog_module.validate_catalog(catalog, project_root=PROJECT_ROOT)

        self.assertTrue(any("duplicate capability id KRN-01" in error for error in errors))
        self.assertTrue(any("unknown dependency UNKNOWN-99" in error for error in errors))

    def test_execution_outcome_cannot_be_used_as_maturity(self) -> None:
        catalog_module = load_catalog_module()
        catalog = minimal_catalog()
        catalog["capabilities"][0]["status"] = "SUCCESS"

        errors = catalog_module.validate_catalog(catalog, project_root=PROJECT_ROOT)

        self.assertTrue(any("invalid status SUCCESS" in error for error in errors))

    def test_vendor_capability_requires_existing_version_profile(self) -> None:
        catalog_module = load_catalog_module()
        catalog = minimal_catalog()
        catalog["capabilities"][0]["vendor"] = "openai"
        catalog["capabilities"][0]["spec_version"] = "missing-profile"

        errors = catalog_module.validate_catalog(catalog, project_root=PROJECT_ROOT)

        self.assertTrue(any("unknown version profile missing-profile" in error for error in errors))

    def test_load_rejects_non_object_document(self) -> None:
        catalog_module = load_catalog_module()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yaml"
            path.write_text("[]\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "catalog root must be an object"):
                catalog_module.load_catalog(path)

    def test_legacy_parser_includes_final_entry_without_trailing_comma(self) -> None:
        catalog_module = load_catalog_module()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "map.html"
            path.write_text(
                "C('KRN-01','core','First','CORE_REQUIRED','runtime','MISSING','一期核心','contract','accept'),\n"
                "C('SEC-04','security','Last','DEFERRED_SECURITY','runtime','MISSING','安全后续','contract','accept')\n",
                encoding="utf-8",
            )

            entries = catalog_module.parse_legacy_capabilities(path)

        self.assertEqual(["KRN-01", "SEC-04"], [entry[0] for entry in entries])

    def test_phase_one_closure_evidence_is_bound_to_the_intended_capability_ids(self) -> None:
        catalog_module = load_catalog_module()
        catalog = catalog_module.load_catalog(PROJECT_ROOT / "capabilities" / "catalog.yaml")
        by_id = {entry["id"]: entry for entry in catalog["capabilities"]}
        expected = {
            "KRN-05": "SUPPORTED",
            "MCP-06": "SUPPORTED",
            "MCP-07": "SUPPORTED",
            "MCP-08": "SUPPORTED",
            "MCP-10": "SUPPORTED",
            "MCP-15": "SUPPORTED",
            "PRV-01": "SUPPORTED",
            "PRV-12": "SUPPORTED",
            "HST-01": "SUPPORTED",
            "HST-04": "SUPPORTED",
            "SES-02": "VERIFIED",
            "SES-07": "SUPPORTED",
            "SES-10": "SUPPORTED",
            "SES-11": "SUPPORTED",
            "ORC-08": "SUPPORTED",
            "BG-03": "VERIFIED",
            "COR-08": "SUPPORTED",
        }
        phase_one_gap_closure = {
            "FMT-09": "SUPPORTED", "FMT-10": "SUPPORTED", "FMT-14": "VERIFIED",
            "FMT-15": "SUPPORTED", "FMT-16": "VERIFIED", "FMT-18": "VERIFIED",
            "HOK-05": "SUPPORTED", "MCP-18": "VERIFIED", "PRV-03": "PARTIAL",
            "HST-05": "SUPPORTED", "HST-06": "VERIFIED", "HST-07": "VERIFIED",
            "HST-10": "VERIFIED",
        }

        self.assertEqual(expected, {item: by_id[item]["status"] for item in expected})
        self.assertTrue(all(by_id[item]["tests"] and by_id[item]["evidence"] for item in expected))
        self.assertEqual(phase_one_gap_closure, {
            item: by_id[item]["status"] for item in phase_one_gap_closure
        })
        self.assertTrue(all(
            by_id[item]["tests"] and by_id[item]["evidence"] for item in phase_one_gap_closure
        ))
        self.assertEqual("MISSING", by_id["FMT-11"]["status"])
        self.assertEqual("SUPPORTED", by_id["FMT-12"]["status"])
        self.assertEqual("SUPPORTED", by_id["FMT-17"]["status"])

    def test_phase_closure_report_lists_exact_phase_one_missing_capabilities(self) -> None:
        catalog_module = load_catalog_module()
        catalog = catalog_module.load_catalog(PROJECT_ROOT / "capabilities" / "catalog.yaml")

        report = catalog_module.phase_closure_report(catalog, phase="P1")

        self.assertEqual(0, report["missing_count"])
        self.assertEqual([], [entry["id"] for entry in report["missing"]])
        self.assertNotIn("FMT-11", [entry["id"] for entry in report["capabilities"]])
        self.assertNotIn("SEC-03", [entry["id"] for entry in report["capabilities"]])

    def test_phase_exit_rejects_nonverified_required_capabilities_even_with_no_missing(self) -> None:
        catalog_module = load_catalog_module()
        catalog = catalog_module.load_catalog(PROJECT_ROOT / "capabilities" / "catalog.yaml")

        report = catalog_module.phase_exit_report(catalog, phase="P1")

        self.assertFalse(report["passed"])
        self.assertEqual(0, report["inventory"]["missing_count"])
        blockers = {entry["id"]: entry for entry in report["capability_blockers"]}
        self.assertNotIn("FMT-10", blockers)
        self.assertNotIn("HOK-05", blockers)
        self.assertNotIn("FMT-09", blockers)
        self.assertNotIn("ORC-03", blockers)
        self.assertNotIn("HST-02", blockers)
        self.assertNotIn("FMT-07", blockers)

    def test_phase_exit_accepts_supported_local_contract_when_release_maturity_allows_it(self) -> None:
        catalog_module = load_catalog_module()
        catalog = minimal_catalog()
        catalog["capabilities"][0].update({
            "status": "SUPPORTED",
            "milestone": "P1.0",
            "requirement": "CORE_REQUIRED",
            "tests": ["tests.unit.test_runtime"],
            "evidence": ["command:tests exit 0"],
        })

        report = catalog_module.phase_exit_report(
            catalog, phase="P1", accepted_maturities={"SUPPORTED", "VERIFIED"},
        )

        self.assertTrue(report["passed"])
        self.assertEqual([], report["capability_blockers"])

    def test_phase_exit_excludes_deferred_compatibility_capabilities(self) -> None:
        catalog_module = load_catalog_module()
        catalog = minimal_catalog()
        catalog["capabilities"][0].update({
            "id": "PRD-04",
            "status": "PARTIAL",
            "milestone": "P1.4",
            "phase": "兼容性后续",
            "requirement": "CORE_REQUIRED",
            "tests": ["tests.unit.test_runtime"],
            "evidence": ["command:compatibility deferred"],
        })

        report = catalog_module.phase_exit_report(catalog, phase="P1")

        self.assertTrue(report["passed"])
        self.assertEqual([], report["capability_blockers"])

    def test_phase_one_closure_matrix_classifies_every_current_blocker_exactly_once(self) -> None:
        catalog_module = load_catalog_module()
        catalog = catalog_module.load_catalog(PROJECT_ROOT / "capabilities" / "catalog.yaml")
        blockers = {
            entry["id"] for entry in catalog_module.phase_exit_report(catalog, phase="P1")[
                "capability_blockers"
            ]
        }
        matrix_path = PROJECT_ROOT / "capabilities" / "p1-closure.yaml"
        matrix = json.loads(matrix_path.read_text(encoding="utf-8"))
        entries = matrix["capabilities"]
        ids = [entry["id"] for entry in entries]

        self.assertEqual(blockers, set(ids))
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(4, len(ids))
        by_id = {entry["id"]: entry for entry in catalog["capabilities"]}
        self.assertTrue(all(entry["classification"] in {
            "LOCAL_IMPLEMENTATION", "RECORDED_CONFORMANCE", "LIVE_PROVIDER", "LIVE_HOST", "PLATFORM",
        } for entry in entries))
        for entry in entries:
            self.assertTrue(entry["owner"])
            self.assertEqual(f"catalog:{entry['id']}", entry["acceptance"])
            self.assertTrue(by_id[entry["id"]]["acceptance"])
            self.assertIsInstance(entry["tests"], list)
            self.assertIsInstance(entry["evidence"], list)
            self.assertTrue(entry["gate"])

    def test_named_unittest_evidence_resolves_to_real_tests(self) -> None:
        catalog_module = load_catalog_module()
        catalog = catalog_module.load_catalog(PROJECT_ROOT / "capabilities" / "catalog.yaml")
        names = sorted({
            name
            for entry in catalog["capabilities"]
            for name in entry["tests"]
            if name.startswith("tests.")
        })

        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        errors = []
        for test in _iter_tests(suite):
            if isinstance(test, unittest.loader._FailedTest):
                errors.append(str(test._exception))

        self.assertEqual([], errors)


def minimal_catalog() -> dict:
    return {
        "schema_version": 1,
        "version_profiles": [],
        "capabilities": [
            {
                "id": "KRN-01",
                "domain": "core",
                "name": "Runtime IR",
                "kind": "runtime-core",
                "vendor": "runtime",
                "surface": "kernel",
                "spec_version": "runtime-v1",
                "stability": "RUNTIME_EXTENSION",
                "source": {"type": "project-contract", "ref": "P1-01"},
                "requirement": "CORE_REQUIRED",
                "phase": "phase-1",
                "milestone": "P1.0",
                "targets": ["P1-01"],
                "dependencies": [],
                "status": "MISSING",
                "execution_modes": ["runtime"],
                "contract": "Compile declarations into a versioned IR.",
                "acceptance": "Round trip without loss.",
                "tests": [],
                "evidence": [],
                "last_verified": "2026-07-11",
            }
        ],
    }


def _iter_tests(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _iter_tests(test)
        else:
            yield test


if __name__ == "__main__":
    unittest.main()
