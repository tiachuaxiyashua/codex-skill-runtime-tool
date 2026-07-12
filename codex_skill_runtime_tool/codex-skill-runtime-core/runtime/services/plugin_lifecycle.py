"""Transactional lifecycle state for vendor-neutral plugin packages."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence, Tuple

from runtime.state.database import StateDatabase


class PluginLifecycleError(RuntimeError):
    pass


class PluginDependencyError(PluginLifecycleError):
    pass


class PluginAuthorizationError(PluginLifecycleError):
    pass


@dataclass(frozen=True)
class PluginState:
    name: str
    version: str
    enabled: bool
    status: str
    rollback_version: str = None


@dataclass(frozen=True)
class PluginEvent:
    id: int
    name: str
    action: str
    payload: Mapping[str, Any]
    created_at: str


class PluginLifecycleService:
    def __init__(self, database: StateDatabase) -> None:
        self.database = database
        self.database.initialize()

    def install(self, name: str, version: str, *, digest: str, source: Mapping[str, Any],
                dependencies: Sequence[str] = (), authorizations: Sequence[str] = ()) -> PluginState:
        _required(name=name, version=version, digest=digest)
        now = _now()
        with self.database.transaction(write=True) as connection:
            existing_state = connection.execute(
                "SELECT * FROM plugin_state_v7 WHERE name=?", (name,),
            ).fetchone()
            if existing_state is not None and existing_state["status"] != "UNINSTALLED":
                current_package = connection.execute(
                    "SELECT digest FROM plugin_packages_v7 WHERE name=? AND version=?",
                    (name, existing_state["current_version"]),
                ).fetchone()
                if (existing_state["current_version"] == version
                        and current_package is not None
                        and current_package["digest"] == digest):
                    return PluginState(
                        name, version, bool(existing_state["enabled"]), existing_state["status"],
                        existing_state["rollback_version"],
                    )
                raise PluginLifecycleError(f"plugin {name!r} is already installed")
            existing_package = connection.execute(
                "SELECT digest FROM plugin_packages_v7 WHERE name=? AND version=?", (name, version),
            ).fetchone()
            if existing_package is not None and existing_package["digest"] != digest:
                raise PluginLifecycleError(
                    f"plugin {name!r} version {version!r} already has a different digest"
                )
            if existing_package is None:
                connection.execute(
                    "INSERT INTO plugin_packages_v7 VALUES(?,?,?,?,?,?,?)",
                    (name, version, digest, _json(source), _json(tuple(dependencies)),
                     _json(tuple(authorizations)), now),
                )
            if existing_state is None:
                connection.execute(
                    "INSERT INTO plugin_state_v7(name,current_version,rollback_version,enabled,status,updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (name, version, None, 0, "INSTALLED", now),
                )
            else:
                connection.execute(
                    "UPDATE plugin_state_v7 SET current_version=?,rollback_version=NULL,enabled=0,"
                    "status='INSTALLED',updated_at=? WHERE name=?",
                    (version, now, name),
                )
            for authorization in authorizations:
                connection.execute(
                    "INSERT INTO plugin_authorizations_v7 VALUES(?,?,?,?)",
                    (name, authorization, "REQUIRED", now),
                )
            _event(connection, name, "INSTALL", {"version": version, "digest": digest}, now)
        return self.get(name)

    def enable(self, name: str) -> PluginState:
        now = _now()
        with self.database.transaction(write=True) as connection:
            state, package = _current(connection, name)
            _validate_requirements(connection, name, package)
            connection.execute(
                "UPDATE plugin_state_v7 SET enabled=1,status='ENABLED',updated_at=? WHERE name=?",
                (now, name),
            )
            _event(connection, name, "ENABLE", {"version": state["current_version"]}, now)
        return self.get(name)

    def disable(self, name: str) -> PluginState:
        return self._status(name, "DISABLE", enabled=False, status="DISABLED")

    def set_authorization(self, name: str, authorization: str, status: str) -> PluginState:
        if status not in {"REQUIRED", "AUTHORIZED", "DENIED", "EXPIRED"}:
            raise ValueError(f"invalid authorization status: {status}")
        now = _now()
        with self.database.transaction(write=True) as connection:
            _current(connection, name)
            connection.execute(
                "INSERT INTO plugin_authorizations_v7 VALUES(?,?,?,?) "
                "ON CONFLICT(name,authorization) DO UPDATE SET status=excluded.status,updated_at=excluded.updated_at",
                (name, authorization, status, now),
            )
            _event(connection, name, "AUTHORIZATION", {"authorization": authorization, "status": status}, now)
        return self.get(name)

    def upgrade(self, name: str, version: str, *, digest: str, source: Mapping[str, Any],
                dependencies: Sequence[str] = None, authorizations: Sequence[str] = None) -> PluginState:
        _required(name=name, version=version, digest=digest)
        now = _now()
        with self.database.transaction(write=True) as connection:
            state, current = _current(connection, name)
            dependencies = tuple(json.loads(current["dependencies_json"])) if dependencies is None else tuple(dependencies)
            authorizations = tuple(json.loads(current["authorizations_json"])) if authorizations is None else tuple(authorizations)
            package = {
                "dependencies_json": _json(dependencies),
                "authorizations_json": _json(authorizations),
            }
            if state["enabled"]:
                _validate_requirements(connection, name, package)
            connection.execute(
                "INSERT INTO plugin_packages_v7 VALUES(?,?,?,?,?,?,?)",
                (name, version, digest, _json(source), package["dependencies_json"],
                 package["authorizations_json"], now),
            )
            connection.execute(
                "UPDATE plugin_state_v7 SET current_version=?,rollback_version=?,updated_at=? WHERE name=?",
                (version, state["current_version"], now, name),
            )
            for authorization in authorizations:
                connection.execute(
                    "INSERT OR IGNORE INTO plugin_authorizations_v7 VALUES(?,?,?,?)",
                    (name, authorization, "REQUIRED", now),
                )
            _event(connection, name, "UPGRADE", {"from": state["current_version"], "to": version}, now)
        return self.get(name)

    def rollback(self, name: str) -> PluginState:
        now = _now()
        with self.database.transaction(write=True) as connection:
            state, _ = _current(connection, name)
            previous = state["rollback_version"]
            if not previous:
                raise PluginLifecycleError(f"plugin {name!r} has no rollback checkpoint")
            package = connection.execute(
                "SELECT * FROM plugin_packages_v7 WHERE name=? AND version=?", (name, previous),
            ).fetchone()
            if package is None:
                raise PluginLifecycleError(f"plugin {name!r} rollback package {previous!r} is missing")
            if state["enabled"]:
                _validate_requirements(connection, name, package)
            connection.execute(
                "UPDATE plugin_state_v7 SET current_version=?,rollback_version=?,updated_at=? WHERE name=?",
                (previous, state["current_version"], now, name),
            )
            _event(connection, name, "ROLLBACK", {"from": state["current_version"], "to": previous}, now)
        return self.get(name)

    def uninstall(self, name: str) -> PluginState:
        return self._status(name, "UNINSTALL", enabled=False, status="UNINSTALLED")

    def get(self, name: str) -> PluginState:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM plugin_state_v7 WHERE name=?", (name,)).fetchone()
        if row is None:
            raise KeyError(name)
        return PluginState(name, row["current_version"], bool(row["enabled"]), row["status"], row["rollback_version"])

    def events(self, name: str) -> Tuple[PluginEvent, ...]:
        with self.database.transaction() as connection:
            rows = connection.execute("SELECT * FROM plugin_events_v7 WHERE name=? ORDER BY id", (name,)).fetchall()
        return tuple(PluginEvent(row["id"], row["name"], row["action"],
                                 json.loads(row["payload_json"]), row["created_at"]) for row in rows)

    def _status(self, name: str, action: str, *, enabled: bool, status: str) -> PluginState:
        now = _now()
        with self.database.transaction(write=True) as connection:
            state, _ = _current(connection, name)
            if not enabled:
                dependents = []
                for row in connection.execute(
                    "SELECT s.name,p.dependencies_json FROM plugin_state_v7 s "
                    "JOIN plugin_packages_v7 p ON p.name=s.name AND p.version=s.current_version "
                    "WHERE s.enabled=1 AND s.status!='UNINSTALLED' AND s.name!=? ORDER BY s.name",
                    (name,),
                ):
                    if name in json.loads(row["dependencies_json"]):
                        dependents.append(row["name"])
                if dependents:
                    raise PluginDependencyError(
                        f"plugin {name!r} is required by enabled: {', '.join(dependents)}"
                    )
            connection.execute(
                "UPDATE plugin_state_v7 SET enabled=?,status=?,updated_at=? WHERE name=?",
                (int(enabled), status, now, name),
            )
            _event(connection, name, action, {"version": state["current_version"]}, now)
        return self.get(name)


def _current(connection, name):
    state = connection.execute("SELECT * FROM plugin_state_v7 WHERE name=?", (name,)).fetchone()
    if state is None or state["status"] == "UNINSTALLED":
        raise KeyError(name)
    package = connection.execute(
        "SELECT * FROM plugin_packages_v7 WHERE name=? AND version=?",
        (name, state["current_version"]),
    ).fetchone()
    return state, package


def _validate_requirements(connection, name, package):
    missing = []
    for dependency in json.loads(package["dependencies_json"]):
        row = connection.execute(
            "SELECT enabled,status FROM plugin_state_v7 WHERE name=?", (dependency,),
        ).fetchone()
        if row is None or not row["enabled"] or row["status"] == "UNINSTALLED":
            missing.append(dependency)
    if missing:
        raise PluginDependencyError(f"plugin {name!r} requires enabled: {', '.join(missing)}")
    unauthorized = []
    for authorization in json.loads(package["authorizations_json"]):
        row = connection.execute(
            "SELECT status FROM plugin_authorizations_v7 WHERE name=? AND authorization=?",
            (name, authorization),
        ).fetchone()
        if row is None or row["status"] != "AUTHORIZED":
            unauthorized.append(authorization)
    if unauthorized:
        raise PluginAuthorizationError(
            f"plugin {name!r} requires authorization: {', '.join(unauthorized)}"
        )


def _event(connection, name, action, payload, now):
    connection.execute(
        "INSERT INTO plugin_events_v7(name,action,payload_json,created_at) VALUES(?,?,?,?)",
        (name, action, _json(payload), now),
    )


def _required(**values):
    if any(not value for value in values.values()):
        raise ValueError(f"required plugin fields: {', '.join(values)}")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
