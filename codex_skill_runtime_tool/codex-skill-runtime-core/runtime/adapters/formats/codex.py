from __future__ import annotations

import ast
import json
from pathlib import Path

from runtime.frontmatter import parse_frontmatter, read_markdown_document
from runtime.adapters.ports import AdapterCategory, AdapterDescriptor
from runtime.ir.models import ComponentSource, HookSpec, PluginSpec, ToolProviderSpec, WorkflowSpec

from .base import (
    FieldReport, FieldTracker, FormatCompilation, FormatDiagnostic, bind_input_source,
    complete_field_inventory, snapshot_hash,
)
from .hook_events import canonical_hook_event


CODEX_VERSION = "0.142.4"
SKILL_FIELDS = {"name": "SUPPORTED", "description": "SUPPORTED", "license": "SUPPORTED", "metadata": "SUPPORTED"}
INTERFACE_FIELDS = {
    "display_name": "SUPPORTED", "short_description": "SUPPORTED", "default_prompt": "SUPPORTED",
    "icon_small": "SUPPORTED", "icon_large": "SUPPORTED", "policy": "SUPPORTED", "dependencies": "SUPPORTED",
}
PLUGIN_FIELDS = {
    "name": "SUPPORTED", "version": "SUPPORTED", "description": "SUPPORTED", "author": "SUPPORTED",
    "skills": "SUPPORTED", "hooks": "SUPPORTED", "mcp": "SUPPORTED", "mcpServers": "SUPPORTED",
    "apps": "SUPPORTED", "connectors": "SUPPORTED", "dependencies": "SUPPORTED", "interface": "SUPPORTED",
    "keywords": "SUPPORTED", "homepage": "SUPPORTED", "repository": "SUPPORTED", "license": "SUPPORTED",
}
CONFIG_FIELDS = {
    "model": "SUPPORTED", "model_provider": "SUPPORTED", "model_reasoning_effort": "SUPPORTED",
    "profiles": "SUPPORTED", "features": "SUPPORTED", "mcp_servers": "SUPPORTED", "hooks": "SUPPORTED",
    "sandbox_mode": "SUPPORTED", "approval_policy": "SUPPORTED",
}
REQUIREMENT_FIELDS = {
    "allowed_models": "SUPPORTED", "allowed_sandbox_modes": "SUPPORTED", "allowed_approval_policies": "SUPPORTED",
    "required_features": "SUPPORTED", "mcp_servers": "SUPPORTED",
}
CODEX_FIELD_INVENTORY = {
    **{field: "STABLE" for field in SKILL_FIELDS},
    **{field: "STABLE" for field in INTERFACE_FIELDS},
    **{field: "STABLE" for field in PLUGIN_FIELDS},
    **{field: "STABLE" for field in CONFIG_FIELDS},
    **{field: "STABLE" for field in REQUIREMENT_FIELDS},
}
CODEX_EXPERIMENTAL_FIELD_INVENTORY = {
    "v2/ProcessSpawnParams": "EXPERIMENTAL",
    "v2/ProcessSpawnResponse": "EXPERIMENTAL",
    "v2/ProcessTerminateParams": "EXPERIMENTAL",
    "v2/ProcessTerminateResponse": "EXPERIMENTAL",
}


class CodexFormatAdapter:
    def describe(self) -> AdapterDescriptor:
        return AdapterDescriptor(AdapterCategory.FORMAT, "codex", CODEX_VERSION,
                                 frozenset({"skill", "interface", "agents", "config", "requirements", "plugin", "mcp", "apps"}))

    def compile(self, inputs) -> tuple:
        components = []
        for item in inputs:
            if not isinstance(item, dict) or not item.get("root"):
                continue
            compilation = bind_input_source(
                self.compile_root(Path(item["root"])),
                scope=item.get("scope"), priority=item.get("priority"), enabled=item.get("enabled"),
            )
            components.extend(compilation.components)
        return tuple(components)

    def compile_root(self, root: Path) -> FormatCompilation:
        root = Path(root).resolve()
        components, reports, diagnostics, files = [], [], [], {}
        for path in sorted(root.rglob("AGENTS.md")):
            if any(part.startswith(".") and part not in {"."} for part in path.relative_to(root).parts[:-1]):
                continue
            rel = path.relative_to(root).as_posix(); files[rel] = path.read_bytes()
            depth = len(path.relative_to(root).parts) - 1
            parent_name = path.parent.relative_to(root).as_posix()
            if parent_name == ".":
                parent_name = "root"
            components.append(WorkflowSpec(
                name=f"instructions-{parent_name}", namespace="codex",
                instructions=path.read_text(encoding="utf-8"), attributes={"declaration_type": "instructions", "path_depth": depth},
                sources=(ComponentSource("codex", rel, "project", CODEX_VERSION, 30 + depth),),
            ))
            reports.append(FieldReport(rel, "content", "SUPPORTED", CODEX_VERSION, "compiled as hierarchical instructions", "STABLE"))

        for path in sorted(root.rglob("SKILL.md")):
            if ".codex-plugin" in path.parts: continue
            rel = path.relative_to(root).as_posix(); files[rel] = path.read_bytes()
            doc = read_markdown_document(path)
            tracker = FieldTracker("codex", CODEX_VERSION, rel, SKILL_FIELDS)
            known, unknown = tracker.consume(doc.metadata); reports.extend(_stable(tracker.reports))
            interface_path = path.parent / "agents" / "openai.yaml"
            interface = {}
            interface_unknown = {}
            if interface_path.is_file():
                irel = interface_path.relative_to(root).as_posix(); files[irel] = interface_path.read_bytes()
                payload = _yaml(interface_path, diagnostics)
                raw_interface = payload.get("interface", {}) if isinstance(payload, dict) else {}
                itracker = FieldTracker("codex", CODEX_VERSION, irel, INTERFACE_FIELDS)
                interface, interface_unknown = itracker.consume(raw_interface if isinstance(raw_interface, dict) else {})
                reports.extend(_stable(itracker.reports))
            components.append(WorkflowSpec(
                name=str(known.get("name") or path.parent.name), namespace="codex", instructions=doc.body.strip(),
                attributes={"declaration_type": "skill", "description": known.get("description"), "interface": interface,
                            "supporting_files": [item.relative_to(path.parent).as_posix() for item in sorted(path.parent.rglob("*"))
                                                 if item.is_file() and item != path]},
                sources=(ComponentSource("codex", rel, "project", CODEX_VERSION, 30),),
                extensions={"codex": {"unknown": unknown, "interface_unknown": interface_unknown}},
            ))

        self._compile_toml(root / ".codex" / "config.toml", "config", CONFIG_FIELDS, root, components, reports, diagnostics, files)
        self._compile_toml(root / ".codex" / "requirements.toml", "requirements", REQUIREMENT_FIELDS, root, components, reports, diagnostics, files)
        manifest_path = root / ".codex-plugin" / "plugin.json"
        if manifest_path.is_file():
            manifest = _json(manifest_path, diagnostics); rel = manifest_path.relative_to(root).as_posix(); files[rel] = manifest_path.read_bytes()
            tracker = FieldTracker("codex", CODEX_VERSION, rel, PLUGIN_FIELDS)
            known, unknown = tracker.consume(manifest); reports.extend(_stable(tracker.reports))
            components.append(PluginSpec(
                name=str(known.get("name") or root.name), namespace="codex", version=str(known.get("version") or ""),
                dependencies=tuple(known.get("dependencies") or ()), interfaces=(known.get("interface") or {},),
                components=tuple(field for field in ("skills", "hooks", "mcp", "mcpServers", "apps", "connectors") if field in known),
                attributes={key: value for key, value in known.items() if key not in {"name", "version", "dependencies", "interface"}},
                sources=(ComponentSource("codex", rel, "plugin", CODEX_VERSION, 20),), extensions={"codex": {"unknown": unknown}},
            ))
            self._validate_component_paths(
                known, ("skills", "hooks"), root, manifest_path, diagnostics,
            )
            mcp = known.get("mcp") or known.get("mcpServers")
            if isinstance(mcp, dict):
                for name, config in sorted(mcp.items()):
                    components.append(ToolProviderSpec(
                        name=str(name), namespace="codex", provider_type="mcp", transport=config if isinstance(config, dict) else {"value": config},
                        sources=(ComponentSource("codex", rel, "plugin", CODEX_VERSION, 20),),
                    ))
            hook_ref = known.get("hooks")
            if isinstance(hook_ref, str):
                hook_path = (manifest_path.parent.parent / hook_ref).resolve()
                if hook_path.is_file():
                    files[hook_path.relative_to(root).as_posix()] = hook_path.read_bytes()
                    hook_payload = _json(hook_path, diagnostics)
                    hooks = hook_payload.get("hooks", hook_payload) if isinstance(hook_payload, dict) else {}
                    if isinstance(hooks, dict):
                        for event, groups in hooks.items():
                            reports.append(FieldReport(hook_path.relative_to(root).as_posix(), str(event), "SUPPORTED",
                                                       CODEX_VERSION, "compiled hook event", "STABLE"))
                            for index, group in enumerate(groups if isinstance(groups, list) else [groups]):
                                if not isinstance(group, dict): continue
                                handler = group.get("handler") or group
                                components.append(HookSpec(
                                    name=f"{event}-{index}", namespace="codex", event=str(event),
                                    matcher={"value": group.get("matcher")}, handler=handler if isinstance(handler, dict) else {"command": handler},
                                    attributes={"canonical_event": canonical_hook_event("codex", str(event))},
                                    sources=(ComponentSource("codex", hook_path.relative_to(root).as_posix(), "plugin", CODEX_VERSION, 20),),
                                ))
        complete = complete_field_inventory(tuple(reports), vendor="codex", version=CODEX_VERSION,
                                            inventory=CODEX_FIELD_INVENTORY)
        complete += tuple(
            FieldReport("<experimental-version-inventory>", field, "UNSUPPORTED", CODEX_VERSION,
                        "experimental app-server field is not a stable declaration requirement", stability)
            for field, stability in sorted(CODEX_EXPERIMENTAL_FIELD_INVENTORY.items())
        )
        return FormatCompilation(tuple(components), complete, tuple(diagnostics), snapshot_hash(files), ())

    def _compile_toml(self, path, declaration_type, known_fields, root, components, reports, diagnostics, files):
        if not path.is_file(): return
        rel = path.relative_to(root).as_posix(); files[rel] = path.read_bytes()
        payload = _toml(path, diagnostics)
        tracker = FieldTracker("codex", CODEX_VERSION, rel, known_fields)
        known, unknown = tracker.consume(payload); reports.extend(_stable(tracker.reports))
        components.append(WorkflowSpec(
            name=declaration_type, namespace="codex", attributes={"declaration_type": declaration_type, **known},
            sources=(ComponentSource("codex", rel, "project", CODEX_VERSION, 30),), extensions={"codex": {"unknown": unknown}},
        ))

    def _validate_component_paths(self, manifest, fields, root, manifest_path, diagnostics):
        for field in fields:
            reference = manifest.get(field)
            if not isinstance(reference, str):
                continue
            candidate = (root / reference).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                diagnostics.append(FormatDiagnostic(
                    "INVALID_COMPONENT_PATH", manifest_path.relative_to(root).as_posix(),
                    f"{field} path escapes the component root: {reference}",
                ))
                continue
            if not candidate.exists():
                diagnostics.append(FormatDiagnostic(
                    "MISSING_COMPONENT_PATH", manifest_path.relative_to(root).as_posix(),
                    f"{field} path does not exist: {reference}",
                ))


def _stable(reports):
    return [FieldReport(item.source, item.field, item.status, item.version, item.reason, "STABLE") for item in reports]

def _json(path, diagnostics):
    try: return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        diagnostics.append(FormatDiagnostic("PARSE_ERROR", str(path), str(exc))); return {}

def _yaml(path, diagnostics):
    text = path.read_text(encoding="utf-8")
    try:
        import yaml
        value = yaml.safe_load(text) or {}
        return value if isinstance(value, dict) else {}
    except Exception:
        try:
            frontmatter, _ = parse_frontmatter(f"---\n{text}\n---\n")
            return frontmatter
        except Exception as exc:
            diagnostics.append(FormatDiagnostic("PARSE_ERROR", str(path), str(exc))); return {}

def _toml(path, diagnostics):
    content = path.read_text(encoding="utf-8")
    try:
        import tomllib
        return tomllib.loads(content)
    except ImportError:
        pass
    except Exception as exc:
        diagnostics.append(FormatDiagnostic("PARSE_ERROR", str(path), str(exc))); return {}
    result, current = {}, None
    try:
        for raw in content.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line: continue
            if line.startswith("[") and line.endswith("]"):
                parts = line[1:-1].split("."); target = result
                for part in parts: target = target.setdefault(part, {})
                current = target; continue
            key, raw_value = line.split("=", 1); target = current if current is not None else result
            value = raw_value.strip().replace("true", "True").replace("false", "False")
            target[key.strip()] = ast.literal_eval(value)
        return result
    except Exception as exc:
        diagnostics.append(FormatDiagnostic("PARSE_ERROR", str(path), str(exc))); return {}
