from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CORE_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = CORE_ROOT.parent


class PortabilitySmokeTests(unittest.TestCase):
    def test_smoke_reports_public_api_current_schema_and_platform(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            environment = dict(os.environ)
            environment["PYTHONPATH"] = str(CORE_ROOT)
            completed = subprocess.run(
                [
                    sys.executable,
                    str(PROJECT_ROOT / "scripts" / "run_portability_smoke.py"),
                    "--state-root", str(Path(raw_tmp) / "state"),
                ],
                cwd=raw_tmp,
                env=environment,
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )

        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(16, payload["schema_version"])
        self.assertEqual("1.0.0", payload["runtime_version"])
        self.assertEqual(
            ["Approval", "ApprovalConflict", "ApprovalService", "DynamicContextError"],
            payload["public_api"],
        )
        self.assertTrue(payload["platform"])
        self.assertTrue(payload["python"])


if __name__ == "__main__":
    unittest.main()
