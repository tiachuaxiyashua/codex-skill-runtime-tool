from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Tuple

from runtime.state.migrations import SCHEMA_VERSION
from runtime.services.workspace_dependencies import WorkspaceDependencyResolver


class DoctorStatus(str, Enum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"


@dataclass(frozen=True)
class DoctorCheck:
    name: str
    status: DoctorStatus
    message: str
    data: dict


@dataclass(frozen=True)
class DoctorReport:
    status: DoctorStatus
    checks: Tuple[DoctorCheck, ...]

    def to_json(self) -> str:
        value = {"status": self.status.value, "checks": [
            {"name": check.name, "status": check.status.value, "message": check.message,
             "data": check.data} for check in self.checks
        ]}
        return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


class Doctor:
    def __init__(self, state_root: Path, database, *, command_runner: Callable = None,
                 dependency_resolver: WorkspaceDependencyResolver = None) -> None:
        self.state_root = Path(state_root).resolve()
        self.database = database
        self.command_runner = command_runner or _run_command
        self.dependency_resolver = dependency_resolver or WorkspaceDependencyResolver()

    def run(self, *, capacity_warning_bytes: int = 1024 ** 3) -> DoctorReport:
        checks = [self._python(), self._database(), self._state_write(), self._capacity(capacity_warning_bytes),
                  self._workspace_dependencies()]
        checks.extend((self._host("codex"), self._host("claude")))
        status = DoctorStatus.PASS
        if any(check.status == DoctorStatus.FAIL for check in checks):
            status = DoctorStatus.FAIL
        elif any(check.status == DoctorStatus.WARN for check in checks):
            status = DoctorStatus.WARN
        return DoctorReport(status, tuple(checks))

    def _python(self):
        supported = sys.version_info >= (3, 9)
        return DoctorCheck("runtime.python", DoctorStatus.PASS if supported else DoctorStatus.FAIL,
                           platform.python_version(), {"implementation": platform.python_implementation()})

    def _database(self):
        try:
            self.database.initialize()
            version = self.database.schema_version()
            integrity = self.database.integrity_check()
            ok = version == SCHEMA_VERSION and integrity == "ok"
            return DoctorCheck("database.integrity", DoctorStatus.PASS if ok else DoctorStatus.FAIL,
                               f"schema={version} integrity={integrity}", {"schema": version})
        except Exception as exc:
            return DoctorCheck("database.integrity", DoctorStatus.FAIL, str(exc), {})

    def _state_write(self):
        try:
            self.state_root.mkdir(parents=True, exist_ok=True)
            probe = self.state_root / ".doctor-write-probe"
            probe.write_text("ok", encoding="ascii")
            probe.unlink()
            return DoctorCheck("state.writable", DoctorStatus.PASS, "state root writable", {})
        except OSError as exc:
            return DoctorCheck("state.writable", DoctorStatus.FAIL, str(exc), {})

    def _capacity(self, warning_bytes):
        size = sum(path.stat().st_size for path in self.state_root.rglob("*") if path.is_file())
        status = DoctorStatus.WARN if size >= warning_bytes else DoctorStatus.PASS
        return DoctorCheck("state.capacity", status, f"{size} bytes", {"bytes": size,
                           "warning_bytes": warning_bytes})

    def _host(self, executable):
        code, stdout, stderr = self.command_runner((executable, "--version"))
        status = DoctorStatus.PASS if code == 0 else DoctorStatus.WARN
        message = (stdout or stderr or "not available").strip()
        return DoctorCheck(f"host.{executable}", status, message, {"exit_code": code})

    def _workspace_dependencies(self):
        reports = self.dependency_resolver.resolve_all()
        data = {item.name: item.to_dict() for item in reports}
        status = DoctorStatus.PASS if all(item.status == "READY" for item in reports) else DoctorStatus.WARN
        summary = ", ".join(f"{item.name}={item.status}" for item in reports)
        return DoctorCheck("workspace.dependencies", status, summary, data)


def _run_command(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        return result.returncode, result.stdout, result.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)
