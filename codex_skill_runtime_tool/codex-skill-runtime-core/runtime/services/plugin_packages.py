"""Verified, content-addressed plugin package materialization."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Optional, Tuple

from runtime.adapters.formats.claude import ClaudeFormatAdapter
from runtime.adapters.formats.codex import CodexFormatAdapter
from runtime.ir.models import PluginSpec
from runtime.state.database import StateDatabase

from .plugin_lifecycle import PluginLifecycleService, PluginState


class PluginPackageError(RuntimeError):
    pass


@dataclass(frozen=True)
class MaterializedPlugin:
    name: str
    version: str
    digest: str
    package_path: Path
    enabled: bool
    status: str
    rollback_version: Optional[str] = None
    dependencies: Tuple[str, ...] = ()
    authorizations: Tuple[str, ...] = ()


class PluginPackageManager:
    def __init__(self, database: StateDatabase, state_root: Path,
                 *, lifecycle: PluginLifecycleService = None) -> None:
        self.database = database
        self.state_root = Path(state_root).expanduser().resolve()
        self.lifecycle = lifecycle or PluginLifecycleService(database)
        self.packages_root = self.state_root / "plugins" / "packages"
        self.active_root = self.state_root / "plugins" / "active"
        self.staging_root = self.state_root / "plugins" / ".staging"

    def install(self, source: Path, *, expected_name: str = None,
                expected_version: str = None) -> MaterializedPlugin:
        package = self._materialize(source, expected_name=expected_name, expected_version=expected_version)
        state = self.lifecycle.install(
            package.name, package.version, digest=package.digest,
            source={"kind": "materialized", "package": str(package.package_path)},
            dependencies=package.dependencies, authorizations=package.authorizations,
        )
        self._project_active(state)
        return self._value(state)

    def upgrade(self, name: str, source: Path) -> MaterializedPlugin:
        package = self._materialize(source, expected_name=name)
        state = self.lifecycle.upgrade(
            name, package.version, digest=package.digest,
            source={"kind": "materialized", "package": str(package.package_path)},
            dependencies=package.dependencies, authorizations=package.authorizations,
        )
        self._project_active(state)
        return self._value(state)

    def enable(self, name: str) -> MaterializedPlugin:
        state = self.lifecycle.enable(name)
        self._project_active(state)
        return self._value(state)

    def disable(self, name: str) -> MaterializedPlugin:
        state = self.lifecycle.disable(name)
        self._project_active(state)
        return self._value(state)

    def rollback(self, name: str) -> MaterializedPlugin:
        state = self.lifecycle.rollback(name)
        self._project_active(state)
        return self._value(state)

    def uninstall(self, name: str) -> MaterializedPlugin:
        state = self.lifecycle.uninstall(name)
        self._project_active(state)
        return self._value(state)

    def reconcile(self, name: str) -> Optional[Path]:
        state = self.lifecycle.get(name)
        return self._project_active(state)

    def status(self, name: str) -> MaterializedPlugin:
        return self._value(self.lifecycle.get(name))

    def active_package(self, name: str) -> Optional[Path]:
        pointer = self.active_pointer_path(name)
        if not pointer.is_file():
            return None
        try:
            payload = json.loads(pointer.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PluginPackageError(f"invalid active plugin pointer {pointer}: {exc}") from exc
        path = self.package_path(str(payload.get("digest", "")))
        if not path.is_dir():
            raise PluginPackageError(f"active plugin package is missing: {path}")
        return path

    def active_pointer_path(self, name: str) -> Path:
        safe = _safe_name(name)
        return self.active_root / f"{safe}.json"

    def package_path(self, digest: str) -> Path:
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            raise PluginPackageError(f"invalid plugin digest: {digest!r}")
        return self.packages_root / digest

    def list_materializations(self) -> Tuple[MaterializedPlugin, ...]:
        values = []
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT p.name,p.version,p.digest,s.current_version,s.rollback_version,s.enabled,s.status "
                "FROM plugin_packages_v7 p LEFT JOIN plugin_state_v7 s ON s.name=p.name "
                "ORDER BY p.name,p.version"
            ).fetchall()
        for row in rows:
            path = self.package_path(row["digest"])
            if path.is_dir():
                values.append(MaterializedPlugin(
                    row["name"], row["version"], row["digest"], path,
                    bool(row["enabled"] if row["current_version"] == row["version"] else False),
                    row["status"] if row["current_version"] == row["version"] else "INACTIVE",
                    row["rollback_version"],
                ))
        return tuple(values)

    def enabled_packages(self) -> Tuple[Path, ...]:
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT name FROM plugin_state_v7 WHERE enabled=1 AND status='ENABLED' ORDER BY name"
            ).fetchall()
        paths = []
        for row in rows:
            path = self.reconcile(row["name"])
            if path is not None:
                paths.append(path)
        return tuple(paths)

    def _materialize(self, source: Path, *, expected_name: str = None,
                     expected_version: str = None) -> MaterializedPlugin:
        source = Path(source).expanduser().resolve()
        self.staging_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="plugin-", dir=str(self.staging_root)) as raw_stage:
            stage = Path(raw_stage)
            if source.is_dir():
                _validate_directory_entries(source)
                copied = stage / "package"
                shutil.copytree(source, copied, symlinks=True)
                package_root = copied
            elif source.is_file() and zipfile.is_zipfile(source):
                extracted = stage / "archive"
                extracted.mkdir()
                _extract_zip(source, extracted)
                package_root = _archive_plugin_root(extracted)
            else:
                raise PluginPackageError(f"plugin source must be a directory or zip: {source}")

            name, version, dependencies, authorizations = _validate_plugin(
                package_root, expected_name=expected_name, expected_version=expected_version,
            )
            digest = _content_digest(package_root)
            target = self.package_path(digest)
            self.packages_root.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                prepared = stage / digest
                os.replace(str(package_root), str(prepared))
                try:
                    os.replace(str(prepared), str(target))
                except OSError:
                    if not target.is_dir():
                        raise
                    shutil.rmtree(prepared, ignore_errors=True)
            return MaterializedPlugin(
                name, version, digest, target, False, "MATERIALIZED", None,
                dependencies, authorizations,
            )

    def _value(self, state: PluginState) -> MaterializedPlugin:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT digest FROM plugin_packages_v7 WHERE name=? AND version=?",
                (state.name, state.version),
            ).fetchone()
        if row is None:
            raise PluginPackageError(f"plugin package metadata is missing: {state.name}@{state.version}")
        path = self.package_path(row["digest"])
        if not path.is_dir():
            raise PluginPackageError(f"plugin package content is missing: {path}")
        return MaterializedPlugin(
            state.name, state.version, row["digest"], path, state.enabled, state.status,
            state.rollback_version,
        )

    def _project_active(self, state: PluginState) -> Optional[Path]:
        pointer = self.active_pointer_path(state.name)
        if state.status == "UNINSTALLED" or not state.enabled:
            try:
                pointer.unlink()
            except FileNotFoundError:
                pass
            return None
        value = self._value(state)
        payload = {
            "name": value.name, "version": value.version, "digest": value.digest,
            "package": str(value.package_path),
        }
        pointer.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(pointer.parent), prefix=f".{pointer.name}.",
            delete=False,
        ) as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            temporary = Path(handle.name)
        os.replace(str(temporary), str(pointer))
        return value.package_path


def _validate_plugin(root: Path, *, expected_name: str = None,
                     expected_version: str = None) -> tuple[str, str, Tuple[str, ...], Tuple[str, ...]]:
    manifests = [
        path for path in (
            root / ".claude-plugin" / "plugin.json",
            root / ".codex-plugin" / "plugin.json",
        ) if path.is_file()
    ]
    if not manifests:
        raise PluginPackageError("plugin manifest is required")
    identities = []
    constraints = []
    for manifest in manifests:
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PluginPackageError(f"invalid plugin manifest {manifest}: {exc}") from exc
        name, version = str(payload.get("name") or ""), str(payload.get("version") or "")
        if not name or not version:
            raise PluginPackageError(f"plugin manifest requires name and version: {manifest}")
        identities.append((name, version))
        dependencies = tuple(str(item) for item in payload.get("dependencies", ()) if str(item))
        raw_authorizations = payload.get("authorizations", payload.get("permissions", ()))
        authorizations = tuple(str(item) for item in raw_authorizations if str(item)) if isinstance(raw_authorizations, list) else ()
        constraints.append((dependencies, authorizations))
    if len(set(identities)) != 1:
        raise PluginPackageError(f"mixed plugin manifests disagree: {identities}")
    if len(set(constraints)) != 1:
        raise PluginPackageError(f"mixed plugin manifests disagree on constraints: {constraints}")
    name, version = identities[0]
    if expected_name is not None and name != expected_name:
        raise PluginPackageError(f"manifest name {name!r} does not match {expected_name!r}")
    if expected_version is not None and version != expected_version:
        raise PluginPackageError(f"manifest version {version!r} does not match {expected_version!r}")

    compilations = (ClaudeFormatAdapter().compile_root(root), CodexFormatAdapter().compile_root(root))
    diagnostics = [item for compilation in compilations for item in compilation.diagnostics]
    if diagnostics:
        summary = "; ".join(f"{item.code}: {item.message}" for item in diagnostics)
        raise PluginPackageError(f"plugin format validation failed: {summary}")
    plugins = [
        item for compilation in compilations for item in compilation.components
        if isinstance(item, PluginSpec)
    ]
    if not plugins:
        raise PluginPackageError("plugin manifest did not compile into PluginSpec")
    dependencies, authorizations = constraints[0]
    return name, version, dependencies, authorizations


def _validate_directory_entries(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_symlink():
            raise PluginPackageError(f"plugin package contains symlink: {path.relative_to(root)}")
        try:
            mode = path.stat(follow_symlinks=False).st_mode
        except TypeError:  # Python 3.9 pathlib does not expose follow_symlinks.
            mode = os.lstat(path).st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise PluginPackageError(f"plugin package contains special file: {path.relative_to(root)}")


def _extract_zip(archive: Path, target: Path) -> None:
    with zipfile.ZipFile(archive) as handle:
        for info in handle.infolist():
            raw = info.filename.replace("\\", "/")
            path = PurePosixPath(raw)
            mode = info.external_attr >> 16
            unsafe_type = mode and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode))
            if (not raw or raw.startswith("/") or path.is_absolute() or ".." in path.parts
                    or unsafe_type):
                raise PluginPackageError(f"unsafe archive member: {info.filename}")
            destination = target.joinpath(*path.parts)
            if info.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with handle.open(info) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)


def _archive_plugin_root(extracted: Path) -> Path:
    candidates = []
    if (extracted / ".claude-plugin" / "plugin.json").is_file() or (
        extracted / ".codex-plugin" / "plugin.json"
    ).is_file():
        candidates.append(extracted)
    for child in sorted(extracted.iterdir()):
        if child.is_dir() and (
            (child / ".claude-plugin" / "plugin.json").is_file()
            or (child / ".codex-plugin" / "plugin.json").is_file()
        ):
            candidates.append(child)
    if len(candidates) != 1:
        raise PluginPackageError(f"zip must contain exactly one plugin root, found {len(candidates)}")
    return candidates[0]


def _content_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        if path.is_symlink():
            raise PluginPackageError(f"plugin package contains symlink: {path.relative_to(root)}")
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def _safe_name(name: str) -> str:
    if not name or any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for character in name):
        raise PluginPackageError(f"invalid plugin name: {name!r}")
    return name
