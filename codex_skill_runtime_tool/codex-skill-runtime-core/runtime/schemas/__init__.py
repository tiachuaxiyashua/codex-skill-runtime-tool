"""Stable accessors for JSON schemas shipped with the runtime package."""

from pathlib import Path


_SCHEMA_ROOT = Path(__file__).resolve().parent


def schema_path(name: str) -> Path:
    if Path(name).name != name or not name.endswith(".schema.json"):
        raise ValueError(f"invalid schema resource name: {name}")
    path = _SCHEMA_ROOT / name
    if not path.is_file():
        raise FileNotFoundError(name)
    return path


def action_result_schema_path() -> Path:
    return schema_path("action-result.schema.json")


def agent_result_schema_path() -> Path:
    return schema_path("agent-result.schema.json")


__all__ = ["action_result_schema_path", "agent_result_schema_path", "schema_path"]
