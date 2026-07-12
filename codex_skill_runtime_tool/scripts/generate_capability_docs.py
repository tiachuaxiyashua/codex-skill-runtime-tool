#!/usr/bin/env python3
"""Generate capability views from the canonical catalog."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any


HTML_START = "      // CAPABILITY_DATA_START"
HTML_END = "      // CAPABILITY_DATA_END"
SUMMARY_START = "<!-- CAPABILITY_SUMMARY_START -->"
SUMMARY_END = "<!-- CAPABILITY_SUMMARY_END -->"


def load_catalog(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("catalog root must be an object")
    return payload


def _js_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'").replace("\r", "\\r").replace("\n", "\\n") + "'"


def render_html_payload(catalog: dict[str, Any]) -> str:
    lines = []
    for entry in catalog["capabilities"]:
        values = [
            entry["id"],
            entry["domain"],
            entry["name"],
            entry["requirement"],
            entry["surface"],
            entry["status"],
            entry["phase"],
            entry["contract"],
            entry["acceptance"],
        ]
        lines.append("      C(" + ",".join(_js_string(value) for value in values) + "),")
    if lines:
        lines[-1] = lines[-1][:-1]
    return "\n".join(lines)


def render_summary(catalog: dict[str, Any]) -> str:
    capabilities = catalog["capabilities"]
    milestones = Counter(entry["milestone"] for entry in capabilities)
    statuses = Counter(entry["status"] for entry in capabilities)
    milestone_text = "、".join(f"`{key}` {milestones[key]} 项" for key in sorted(milestones))
    status_text = "、".join(f"`{key}` {statuses[key]} 项" for key in sorted(statuses))
    return "\n".join(
        [
            f"> Catalog 自动摘要：共 {len(capabilities)} 项；里程碑分布：{milestone_text}。",
            f"> 当前成熟度分布：{status_text}。",
            "> 此区块由 `scripts/generate_capability_docs.py` 生成，禁止手工编辑。",
        ]
    )


def render_version_profiles(catalog: dict[str, Any]) -> dict[str, str]:
    return {
        f"{profile['id']}.yaml": json.dumps(profile, ensure_ascii=False, indent=2) + "\n"
        for profile in catalog["version_profiles"]
    }


def _replace_block(text: str, start: str, end: str, payload: str, *, append_if_missing: bool) -> str:
    if start in text and end in text:
        before, remainder = text.split(start, 1)
        _, after = remainder.split(end, 1)
        return before + start + "\n" + payload + "\n" + end + after
    if not append_if_missing:
        raise ValueError(f"missing generated markers {start} / {end}")
    return text.rstrip() + "\n\n" + start + "\n" + payload + "\n" + end + "\n"


def _html_path(project_root: Path) -> Path:
    local = project_root / "claude-codex-mechanism-map.html"
    return local if local.exists() else project_root.parent / "claude-codex-mechanism-map.html"


def expected_views(project_root: Path) -> dict[Path, str]:
    catalog = load_catalog(project_root / "capabilities" / "catalog.yaml")
    html_path = _html_path(project_root)
    ledger_path = project_root / "docs" / "UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md"
    try:
        html = _replace_block(
            html_path.read_text(encoding="utf-8"),
            HTML_START,
            HTML_END,
            render_html_payload(catalog),
            append_if_missing=False,
        )
    except (OSError, ValueError) as exc:
        raise ValueError(f"{html_path}: {exc}") from exc
    try:
        ledger = _replace_block(
            ledger_path.read_text(encoding="utf-8"),
            SUMMARY_START,
            SUMMARY_END,
            render_summary(catalog),
            append_if_missing=True,
        )
    except (OSError, ValueError) as exc:
        raise ValueError(f"{ledger_path}: {exc}") from exc
    views = {html_path: html, ledger_path: ledger}
    versions_dir = project_root / "capabilities" / "versions"
    for filename, contents in render_version_profiles(catalog).items():
        views[versions_dir / filename] = contents
    return views


def check_generated_views(project_root: Path) -> list[str]:
    drift = []
    try:
        views = expected_views(project_root)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return [str(exc)]
    expected_paths = set(views)
    versions_dir = project_root / "capabilities" / "versions"
    actual_version_paths = set(versions_dir.glob("*.yaml")) if versions_dir.exists() else set()
    for extra in sorted(actual_version_paths - expected_paths):
        drift.append(f"unexpected generated version profile: {extra}")
    for path, expected in views.items():
        if not path.exists():
            drift.append(f"missing generated artifact: {path}")
        elif path.read_text(encoding="utf-8") != expected:
            drift.append(f"generated artifact drift: {path}")
    return drift


def write_generated_views(project_root: Path) -> None:
    for path, contents in expected_views(project_root).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    project_root = Path(__file__).resolve().parents[1]
    if args.check:
        drift = check_generated_views(project_root)
        if drift:
            for item in drift:
                print(f"ERROR: {item}", file=sys.stderr)
            return 1
        print("capability generated views are current")
        return 0
    write_generated_views(project_root)
    print("generated capability HTML, ledger summary, and version profiles")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
