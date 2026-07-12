from __future__ import annotations

import io
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple


@dataclass(frozen=True)
class RequiredSuite:
    name: str
    path: Path
    pattern: str = "test*.py"


@dataclass(frozen=True)
class SuiteResult:
    name: str
    discovered: int
    failures: int
    errors: int
    error: str = ""


@dataclass(frozen=True)
class ReleaseGateResult:
    passed: bool
    suites: Tuple[SuiteResult, ...]


class ReleaseGate:
    def __init__(self, suites) -> None:
        self.suites = tuple(suites)

    def run(self) -> ReleaseGateResult:
        results = []
        for required in self.suites:
            loader = unittest.TestLoader()
            modules_before = set(sys.modules)
            try:
                suite = loader.discover(str(required.path), pattern=required.pattern)
                discovered = suite.countTestCases()
                if discovered == 0:
                    results.append(SuiteResult(required.name, 0, 0, 0,
                                               f"required suite discovered zero tests: {required.path}"))
                    continue
                stream = io.StringIO()
                run = unittest.TextTestRunner(stream=stream, verbosity=1).run(suite)
                results.append(SuiteResult(required.name, discovered, len(run.failures), len(run.errors),
                                           "" if run.wasSuccessful() else stream.getvalue()))
            except Exception as exc:
                results.append(SuiteResult(required.name, 0, 0, 1, f"{type(exc).__name__}: {exc}"))
            finally:
                for name in set(sys.modules) - modules_before:
                    module = sys.modules.get(name)
                    source = getattr(module, "__file__", "") or ""
                    try:
                        Path(source).resolve().relative_to(required.path.resolve())
                    except (OSError, ValueError):
                        continue
                    sys.modules.pop(name, None)
        passed = bool(results) and all(not item.error and item.failures == 0 and item.errors == 0
                                       for item in results)
        return ReleaseGateResult(passed, tuple(results))
