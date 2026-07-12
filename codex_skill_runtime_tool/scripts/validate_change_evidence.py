#!/usr/bin/env python3
"""Validate target, capability, and evidence traceability for OpenSpec changes."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


TARGET_PATTERN = re.compile(r"\bP[123]-\d{2}\b")
CAPABILITY_PATTERN = re.compile(r"\b[A-Z]{2,4}-\d{2}\b")
VERSION_PATTERN = re.compile(r"(?i)\b(?:versions?|environment|python|codex|claude|mcp)\b.*\d")
COMMAND_PATTERN = re.compile(r"`[^`]*(?:python|openspec|pytest|npm|playwright|compileall|unittest)[^`]*`")
EXIT_PATTERN = re.compile(r"(?i)\b(?:exit(?:ed)?|exit code|退出码)\s*(?::|=|is|为)?\s*0\b")
COMMIT_PATTERN = re.compile(r"(?i)\bcommit\s*(?::|=|is|为)?\s*(?:[0-9a-f]{7,40}|WORKTREE)\b")


def load_catalog_ids(path: Path) -> set[str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {entry["id"] for entry in payload["capabilities"]}


def validate_change(change_dir: Path, *, catalog_ids: set[str]) -> list[str]:
    errors: list[str] = []
    required_files = ["proposal.md", "design.md", "tasks.md", "evidence.md"]
    missing_files = [name for name in required_files if not (change_dir / name).is_file()]
    if missing_files:
        return [f"missing change artifacts: {', '.join(missing_files)}"]
    proposal = (change_dir / "proposal.md").read_text(encoding="utf-8")
    evidence = (change_dir / "evidence.md").read_text(encoding="utf-8")
    target_ids = set(TARGET_PATTERN.findall(proposal))
    capability_ids = set(CAPABILITY_PATTERN.findall(proposal)) - target_ids
    if not target_ids:
        errors.append("proposal must reference at least one target ID")
    if not capability_ids:
        errors.append("proposal must reference at least one capability ID")
    for capability_id in sorted(capability_ids - catalog_ids):
        errors.append(f"unknown capability ID {capability_id}")
    if not VERSION_PATTERN.search(evidence):
        errors.append("evidence must record at least one environment version")
    if not COMMAND_PATTERN.search(evidence):
        errors.append("evidence must record at least one test command in backticks")
    if not EXIT_PATTERN.search(evidence):
        errors.append("evidence must record an exit code 0")
    if not COMMIT_PATTERN.search(evidence):
        errors.append("evidence must record a commit SHA or Commit: WORKTREE while active")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("change", nargs="?")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    project_root = Path(__file__).resolve().parents[1]
    changes_root = project_root / "openspec" / "changes"
    catalog_ids = load_catalog_ids(project_root / "capabilities" / "catalog.yaml")
    if args.all:
        change_dirs = sorted(path for path in changes_root.iterdir() if path.is_dir() and path.name != "archive")
    elif args.change:
        change_dirs = [changes_root / args.change]
    else:
        parser.error("provide a change name or --all")
    failed = False
    for change_dir in change_dirs:
        errors = validate_change(change_dir, catalog_ids=catalog_ids)
        if errors:
            failed = True
            for error in errors:
                print(f"ERROR [{change_dir.name}]: {error}", file=sys.stderr)
        else:
            print(f"change evidence valid: {change_dir.name}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
