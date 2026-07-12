#!/usr/bin/env python3
"""Validate and migrate the Universal Agent Runtime capability catalog."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any


MATURITY_STATES = {
    "MISSING",
    "PARTIAL",
    "EMULATED",
    "NATIVE_PASS_THROUGH",
    "SUPPORTED",
    "VERIFIED",
    "DEPRECATED",
    "BLOCKED_BY_UPSTREAM",
}
STABILITY_STATES = {"STABLE", "EXPERIMENTAL", "OBSERVED", "RUNTIME_EXTENSION"}
REQUIREMENT_CLASSES = {
    "CORE_REQUIRED",
    "FORMAT_REQUIRED",
    "HOST_REQUIRED",
    "PROVIDER_REQUIRED",
    "ECOSYSTEM_OPTIONAL",
    "DEFERRED_SECURITY",
}
KINDS = {"runtime-core", "format", "host", "provider", "protocol", "tool", "product"}
EXECUTION_MODES = {"native", "runtime", "degraded"}
REQUIRED_FIELDS = {
    "id",
    "domain",
    "name",
    "kind",
    "vendor",
    "surface",
    "spec_version",
    "stability",
    "source",
    "requirement",
    "phase",
    "milestone",
    "targets",
    "dependencies",
    "status",
    "execution_modes",
    "contract",
    "acceptance",
    "tests",
    "evidence",
    "last_verified",
}
CAPABILITY_PATTERN = re.compile(r"^\s*C\((.*)\),?\s*$")


def load_catalog(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read catalog {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid catalog JSON in {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("catalog root must be an object")
    return payload


def validate_catalog(catalog: dict[str, Any], *, project_root: Path) -> list[str]:
    errors: list[str] = []
    if catalog.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    profiles = catalog.get("version_profiles", [])
    capabilities = catalog.get("capabilities", [])
    if not isinstance(profiles, list):
        errors.append("version_profiles must be an array")
        profiles = []
    if not isinstance(capabilities, list):
        errors.append("capabilities must be an array")
        capabilities = []

    profile_ids = {
        profile.get("id")
        for profile in profiles
        if isinstance(profile, dict) and isinstance(profile.get("id"), str)
    }
    ids = [entry.get("id") for entry in capabilities if isinstance(entry, dict)]
    counts = Counter(value for value in ids if isinstance(value, str))
    for capability_id, count in sorted(counts.items()):
        if count > 1:
            errors.append(f"duplicate capability id {capability_id}")
    known_ids = set(counts)

    for index, entry in enumerate(capabilities):
        label = f"capabilities[{index}]"
        if not isinstance(entry, dict):
            errors.append(f"{label} must be an object")
            continue
        capability_id = entry.get("id")
        if isinstance(capability_id, str):
            label = capability_id
        missing = sorted(REQUIRED_FIELDS - set(entry))
        if missing:
            errors.append(f"{label}: missing fields {', '.join(missing)}")
        unknown = sorted(set(entry) - REQUIRED_FIELDS)
        if unknown:
            errors.append(f"{label}: unknown fields {', '.join(unknown)}")
        if entry.get("kind") not in KINDS:
            errors.append(f"{label}: invalid kind {entry.get('kind')}")
        if entry.get("stability") not in STABILITY_STATES:
            errors.append(f"{label}: invalid stability {entry.get('stability')}")
        if entry.get("requirement") not in REQUIREMENT_CLASSES:
            errors.append(f"{label}: invalid requirement {entry.get('requirement')}")
        if entry.get("status") not in MATURITY_STATES:
            errors.append(f"{label}: invalid status {entry.get('status')}")
        spec_version = entry.get("spec_version")
        if spec_version not in profile_ids:
            errors.append(f"{label}: unknown version profile {spec_version}")
        modes = entry.get("execution_modes")
        if not isinstance(modes, list) or not modes or any(mode not in EXECUTION_MODES for mode in modes):
            errors.append(f"{label}: invalid execution_modes {modes}")
        for field in ("targets", "dependencies", "tests", "evidence"):
            if not isinstance(entry.get(field), list):
                errors.append(f"{label}: {field} must be an array")
        for dependency in entry.get("dependencies", []):
            if dependency not in known_ids:
                errors.append(f"{label}: unknown dependency {dependency}")
        source = entry.get("source")
        if not isinstance(source, dict) or not isinstance(source.get("type"), str) or not isinstance(source.get("ref"), str):
            errors.append(f"{label}: source must contain string type and ref")
        for evidence in entry.get("evidence", []):
            if isinstance(evidence, str) and evidence.startswith("file:"):
                evidence_path = project_root / evidence.removeprefix("file:")
                if not evidence_path.exists():
                    errors.append(f"{label}: missing evidence file {evidence_path}")
    return errors


def parse_legacy_capabilities(html_path: Path) -> list[tuple[str, ...]]:
    entries: list[tuple[str, ...]] = []
    for line_number, line in enumerate(html_path.read_text(encoding="utf-8").splitlines(), 1):
        match = CAPABILITY_PATTERN.match(line)
        if not match:
            continue
        try:
            values = ast.literal_eval(f"({match.group(1)})")
        except (SyntaxError, ValueError) as exc:
            raise ValueError(f"cannot parse capability at {html_path}:{line_number}: {exc}") from exc
        if not isinstance(values, tuple) or len(values) != 9 or not all(isinstance(value, str) for value in values):
            raise ValueError(f"invalid capability tuple at {html_path}:{line_number}")
        entries.append(values)
    return entries


def migrate_legacy(html_path: Path) -> dict[str, Any]:
    entries = parse_legacy_capabilities(html_path)
    capabilities = [_migrate_entry(values) for values in entries]
    return {
        "schema_version": 1,
        "generated_from": "claude-codex-mechanism-map.html",
        "version_profiles": _version_profiles(),
        "capabilities": capabilities,
    }


def _migrate_entry(values: tuple[str, ...]) -> dict[str, Any]:
    capability_id, domain, name, requirement, platform, status, phase, contract, acceptance = values
    prefix = capability_id.split("-", 1)[0]
    kind = _kind_for(prefix)
    vendor, profile, stability = _source_for(platform, kind)
    targets, milestone = _targets_for(capability_id, prefix, phase)
    dependencies = [] if prefix == "KRN" else ["KRN-01"]
    modes = ["runtime"]
    if status == "NATIVE_PASS_THROUGH":
        modes = ["native", "degraded"]
    elif vendor not in {"runtime", "universal"}:
        modes = ["native", "runtime", "degraded"]
    return {
        "id": capability_id,
        "domain": domain,
        "name": name,
        "kind": kind,
        "vendor": vendor,
        "surface": platform,
        "spec_version": profile,
        "stability": stability,
        "source": {"type": "verified-inventory", "ref": f"claude-codex-mechanism-map.html#{capability_id}"},
        "requirement": requirement,
        "phase": phase,
        "milestone": milestone,
        "targets": targets,
        "dependencies": dependencies,
        "status": status,
        "execution_modes": modes,
        "contract": contract,
        "acceptance": acceptance,
        "tests": [],
        "evidence": [],
        "last_verified": "2026-07-11",
    }


def _kind_for(prefix: str) -> str:
    if prefix in {"FMT", "HOK"}:
        return "format"
    if prefix == "MCP":
        return "protocol"
    if prefix == "PRV":
        return "provider"
    if prefix in {"HST", "SES"}:
        return "host"
    if prefix in {"TLS", "BG"}:
        return "tool"
    if prefix == "PRD":
        return "product"
    return "runtime-core"


def _source_for(platform: str, kind: str) -> tuple[str, str, str]:
    lower = platform.lower()
    if kind == "protocol" or "mcp" in lower:
        return "model-context-protocol", "mcp-2025-11-25", "STABLE"
    has_claude = "claude" in lower or "anthropic" in lower
    has_codex = "codex" in lower or "openai" in lower
    if has_claude and has_codex:
        return "multiple", "universal-phase1", "OBSERVED"
    if has_claude:
        return "anthropic", "claude-code-2.1.177", "OBSERVED"
    if has_codex:
        return "openai", "codex-0.142.4-stable", "OBSERVED"
    if "deepseek" in lower:
        return "deepseek", "deepseek-phase2-baseline", "OBSERVED"
    if "glm" in lower:
        return "zhipu", "glm-phase2-baseline", "OBSERVED"
    return "runtime", "runtime-v1", "RUNTIME_EXTENSION"


def _targets_for(capability_id: str, prefix: str, phase: str) -> tuple[list[str], str]:
    number = int(capability_id.split("-", 1)[1])
    if capability_id == "PRV-13":
        return ["P2-01"], "P2"
    if capability_id == "PRV-14":
        return ["P2-02"], "P2"
    if phase.startswith("三期") or capability_id in {"FMT-11", "PRV-15"}:
        return ["P3-01"], "P3"
    if prefix == "KRN":
        return ["P1-01"], "P1.0"
    if prefix == "FMT":
        return (["P1-02"] if number % 2 == 0 else ["P1-03"]), "P1.1"
    if prefix == "HOK":
        return ["P1-02", "P1-03"], "P1.1"
    if prefix == "MCP":
        return ["P1-13"], "P1.3"
    if prefix == "PRV":
        return ["P1-05"], "P1.2"
    if prefix in {"HST", "SES"}:
        return ["P1-06"], "P1.2"
    if prefix in {"ORC", "BG"}:
        return ["P1-14"], "P1.3"
    if prefix == "TLS":
        return ["P1-13", "P1-06"], "P1.3"
    if prefix == "COR":
        return ["P1-07"], "P1.0"
    if prefix == "STA":
        return ["P1-08"], "P1.0"
    if prefix == "PER":
        return ["P1-09"], "P1.4"
    if prefix == "PRD":
        return ["P1-11", "P1-12"], "P1.4"
    return ["P1-12"], "security-later"


def _version_profiles() -> list[dict[str, Any]]:
    return [
        {"id": "runtime-v1", "owner": "runtime", "stability": "RUNTIME_EXTENSION", "source": "docs/UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md", "last_verified": "2026-07-11"},
        {"id": "universal-phase1", "owner": "multiple", "stability": "OBSERVED", "source": "docs/UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md", "last_verified": "2026-07-11"},
        {"id": "claude-code-2.1.177", "owner": "anthropic", "stability": "OBSERVED", "source": "local:claude --version and sdk-tools.d.ts", "last_verified": "2026-07-11"},
        {"id": "codex-0.142.4-stable", "owner": "openai", "stability": "OBSERVED", "source": "local:codex app-server generate-json-schema", "last_verified": "2026-07-11"},
        {"id": "codex-0.142.4-experimental", "owner": "openai", "stability": "EXPERIMENTAL", "source": "local:codex app-server generate-json-schema --experimental", "last_verified": "2026-07-11"},
        {"id": "mcp-2025-03-26", "owner": "model-context-protocol", "stability": "STABLE", "source": "MCP negotiated protocol baseline", "last_verified": "2026-07-11"},
        {"id": "mcp-2025-11-25", "owner": "model-context-protocol", "stability": "STABLE", "source": "local:@modelcontextprotocol/sdk", "last_verified": "2026-07-11"},
        {"id": "deepseek-phase2-baseline", "owner": "deepseek", "stability": "OBSERVED", "source": "phase-2 version freeze required", "last_verified": "2026-07-11"},
        {"id": "glm-phase2-baseline", "owner": "zhipu", "stability": "OBSERVED", "source": "phase-2 version freeze required", "last_verified": "2026-07-11"},
    ]


def write_catalog(path: Path, catalog: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def phase_closure_report(catalog: dict[str, Any], *, phase: str) -> dict[str, Any]:
    """Return the deterministic capability closure view for a release phase."""
    capabilities = sorted(
        (
            entry
            for entry in catalog.get("capabilities", [])
            if isinstance(entry, dict)
            and isinstance(entry.get("milestone"), str)
            and (entry["milestone"] == phase or entry["milestone"].startswith(f"{phase}."))
        ),
        key=lambda entry: entry["id"],
    )
    counts = Counter(entry["status"] for entry in capabilities)
    return {
        "phase": phase,
        "capability_count": len(capabilities),
        "status_counts": dict(sorted(counts.items())),
        "missing_count": counts.get("MISSING", 0),
        "missing": [entry for entry in capabilities if entry["status"] == "MISSING"],
        "capabilities": capabilities,
    }


def phase_exit_report(
    catalog: dict[str, Any], *, phase: str,
    accepted_maturities: set[str] | None = None,
) -> dict[str, Any]:
    """Return exact capability blockers for a release-phase exit decision."""
    accepted = accepted_maturities or {"SUPPORTED", "VERIFIED"}
    inventory = phase_closure_report(catalog, phase=phase)
    required = [
        entry for entry in inventory["capabilities"]
        if entry.get("requirement") not in {"ECOSYSTEM_OPTIONAL", "DEFERRED_SECURITY"}
        and entry.get("phase") != "兼容性后续"
    ]
    blockers = [
        {
            "id": entry["id"],
            "name": entry["name"],
            "status": entry["status"],
            "requirement": entry["requirement"],
            "acceptance": entry["acceptance"],
            "tests": entry["tests"],
            "evidence": entry["evidence"],
        }
        for entry in required
        if entry.get("status") not in accepted
    ]
    return {
        "phase": phase,
        "passed": not blockers,
        "accepted_maturities": sorted(accepted),
        "required_count": len(required),
        "inventory": inventory,
        "capability_blockers": blockers,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate_parser = subparsers.add_parser("validate")
    validate_parser.add_argument("--catalog", type=Path)
    report_parser = subparsers.add_parser("phase-report")
    report_parser.add_argument("--catalog", type=Path)
    report_parser.add_argument("--phase", default="P1")
    exit_parser = subparsers.add_parser("phase-exit")
    exit_parser.add_argument("--catalog", type=Path)
    exit_parser.add_argument("--phase", default="P1")
    migrate_parser = subparsers.add_parser("migrate-html")
    migrate_parser.add_argument("--html", type=Path)
    migrate_parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    project_root = Path(__file__).resolve().parents[1]
    catalog_path = args.catalog if getattr(args, "catalog", None) else project_root / "capabilities" / "catalog.yaml"
    if args.command == "migrate-html":
        html_path = args.html or project_root.parent / "claude-codex-mechanism-map.html"
        output_path = args.output or catalog_path
        write_catalog(output_path, migrate_legacy(html_path))
        print(f"migrated {len(load_catalog(output_path)['capabilities'])} capabilities to {output_path}")
        return 0

    try:
        catalog = load_catalog(catalog_path)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    errors = validate_catalog(catalog, project_root=project_root)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if args.command == "phase-report":
        print(json.dumps(phase_closure_report(catalog, phase=args.phase), ensure_ascii=False, indent=2))
        return 0
    if args.command == "phase-exit":
        report = phase_exit_report(catalog, phase=args.phase)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 2
    print(f"catalog valid: {len(catalog['capabilities'])} capabilities")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
