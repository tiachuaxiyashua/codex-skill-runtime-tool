from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
VALIDATOR_MODULE = PROJECT_ROOT / "scripts" / "validate_change_evidence.py"


def load_validator_module():
    spec = importlib.util.spec_from_file_location("validate_change_evidence", VALIDATOR_MODULE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {VALIDATOR_MODULE}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ChangeEvidenceTests(unittest.TestCase):
    def test_complete_change_is_valid(self) -> None:
        validator = load_validator_module()
        with change_fixture(
            proposal="Targets: `P1-01`; capabilities: `KRN-01`.",
            evidence="Versions: Codex 0.142.4, Python 3.12. Tests: `python3 -m unittest` exit 0. Commit: abc1234.",
        ) as change:
            errors = validator.validate_change(change, catalog_ids={"KRN-01"})

        self.assertEqual([], errors)

    def test_missing_target_and_capability_are_reported(self) -> None:
        validator = load_validator_module()
        with change_fixture(proposal="No traceability.", evidence="No evidence.") as change:
            errors = validator.validate_change(change, catalog_ids={"KRN-01"})

        self.assertTrue(any("target ID" in error for error in errors))
        self.assertTrue(any("capability ID" in error for error in errors))

    def test_unknown_capability_is_rejected(self) -> None:
        validator = load_validator_module()
        with change_fixture(
            proposal="Targets: `P1-01`; capabilities: `BAD-99`.",
            evidence="Versions: Codex 0.142.4. Tests: command exit 0. Commit: abc1234.",
        ) as change:
            errors = validator.validate_change(change, catalog_ids={"KRN-01"})

        self.assertTrue(any("unknown capability ID BAD-99" in error for error in errors))

    def test_evidence_requires_versions_commands_exit_codes_and_commit(self) -> None:
        validator = load_validator_module()
        with change_fixture(
            proposal="Targets: `P1-01`; capabilities: `KRN-01`.",
            evidence="Tests were run.",
        ) as change:
            errors = validator.validate_change(change, catalog_ids={"KRN-01"})

        self.assertTrue(any("environment version" in error for error in errors))
        self.assertTrue(any("test command" in error for error in errors))
        self.assertTrue(any("exit code" in error for error in errors))
        self.assertTrue(any("commit" in error for error in errors))


class change_fixture:
    def __init__(self, *, proposal: str, evidence: str):
        self.proposal = proposal
        self.evidence = evidence
        self.temp = tempfile.TemporaryDirectory()

    def __enter__(self) -> Path:
        root = Path(self.temp.name)
        (root / "proposal.md").write_text(self.proposal, encoding="utf-8")
        (root / "design.md").write_text("Design", encoding="utf-8")
        (root / "tasks.md").write_text("- [x] Task", encoding="utf-8")
        (root / "evidence.md").write_text(self.evidence, encoding="utf-8")
        return root

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.temp.cleanup()


if __name__ == "__main__":
    unittest.main()
