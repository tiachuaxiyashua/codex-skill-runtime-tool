"""Portable discovery and version diagnostics for optional workspace runtimes."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Mapping, Optional, Tuple


_ALIASES = {
    "node": ("node",),
    "playwright": ("playwright",),
    "python": ("python3", "python"),
}


@dataclass(frozen=True)
class DependencyCandidate:
    path: Path
    version: str
    source: str

    def to_dict(self) -> dict:
        return {"path": str(self.path), "version": self.version, "source": self.source}


@dataclass(frozen=True)
class DependencyReport:
    name: str
    status: str
    selected: Optional[DependencyCandidate]
    candidates: Tuple[DependencyCandidate, ...]
    minimum_version: str = ""
    message: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "status": self.status,
            "selected": self.selected.to_dict() if self.selected else None,
            "candidates": [item.to_dict() for item in self.candidates],
            "minimum_version": self.minimum_version,
            "message": self.message,
        }


class WorkspaceDependencyResolver:
    def __init__(self, *, env: Mapping[str, str] = None,
                 version_runner: Callable = None) -> None:
        self.env = dict(os.environ if env is None else env)
        self.version_runner = version_runner or self._run_version

    def resolve(self, name: str, *, minimum_version: str = "") -> DependencyReport:
        manifest = self._manifest_candidates(name)
        by_path = {item.path: item for item in manifest}
        for path in self._path_candidates(name):
            if path in by_path:
                continue
            code, output = self.version_runner((str(path), "--version"))
            if code == 0:
                by_path[path] = DependencyCandidate(path, _normalize_version(output), "PATH")
        candidates = tuple(sorted(by_path.values(), key=lambda item: (_version_key(item.version), str(item.path))))
        if not candidates:
            return DependencyReport(name, "MISSING", None, (), minimum_version,
                                    f"{name} was not found in the dependency manifest or PATH")
        compatible = [item for item in candidates if _version_key(item.version) >= _version_key(minimum_version)]
        selected = (compatible or list(candidates))[-1]
        status = "READY" if compatible else "DEGRADED"
        message = (f"selected {selected.version}" if compatible else
                   f"no candidate satisfies minimum version {minimum_version}")
        return DependencyReport(name, status, selected, candidates, minimum_version, message)

    def resolve_all(self) -> Tuple[DependencyReport, ...]:
        return (
            self.resolve("python", minimum_version="3.9"),
            self.resolve("node", minimum_version="18"),
            self.resolve("playwright", minimum_version="1.40"),
        )

    def _manifest_candidates(self, name: str) -> Tuple[DependencyCandidate, ...]:
        raw = self.env.get("SKILL_RUNTIME_WORKSPACE_DEPENDENCIES", "").strip()
        if not raw:
            return ()
        try:
            values = json.loads(raw)
        except json.JSONDecodeError:
            return ()
        candidates = []
        for value in values.get(name, ()) if isinstance(values, dict) else ():
            if not isinstance(value, dict) or not value.get("path"):
                continue
            path = Path(str(value["path"])).expanduser().resolve()
            if not _is_executable(path):
                continue
            version = _normalize_version(str(value.get("version", "")))
            if not version:
                code, output = self.version_runner((str(path), "--version"))
                if code != 0:
                    continue
                version = _normalize_version(output)
            candidates.append(DependencyCandidate(path, version, str(value.get("source") or "manifest")))
        return tuple(candidates)

    def _path_candidates(self, name: str) -> Tuple[Path, ...]:
        aliases = _ALIASES.get(name, (name,))
        suffixes = ("",)
        if os.name == "nt":
            suffixes = tuple(item.lower() for item in self.env.get("PATHEXT", ".EXE;.CMD;.BAT").split(";"))
        found = []
        for raw_root in self.env.get("PATH", "").split(os.pathsep):
            if not raw_root:
                continue
            root = Path(raw_root).expanduser()
            for alias in aliases:
                for suffix in suffixes:
                    path = (root / f"{alias}{suffix}").resolve()
                    if _is_executable(path) and path not in found:
                        found.append(path)
        return tuple(found)

    @staticmethod
    def _run_version(command) -> tuple:
        try:
            completed = subprocess.run(
                command, text=True, capture_output=True, timeout=10, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 127, str(exc)
        return completed.returncode, (completed.stdout or completed.stderr).strip()


def _is_executable(path: Path) -> bool:
    return path.is_file() and (os.name == "nt" or os.access(str(path), os.X_OK))


def _normalize_version(value: str) -> str:
    match = re.search(r"\d+(?:\.\d+){0,3}", value or "")
    return match.group(0) if match else "0"


def _version_key(value: str) -> tuple:
    if not value:
        return ()
    return tuple(int(item) for item in _normalize_version(value).split("."))
