from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from runtime.frontmatter import read_markdown_document
from runtime.adapters.ports import AdapterCategory, AdapterDescriptor
from runtime.ir.models import (
    AgentSpec, ChannelSpec, ComponentSource, GoalSpec, HookSpec, MonitorSpec, PluginSpec,
    ToolProviderSpec, WorkflowGraph, WorkflowSpec,
)

from .base import (
    FieldReport, FieldTracker, FormatCompilation, FormatDiagnostic, bind_input_source,
    complete_field_inventory, snapshot_hash,
)
from .hook_events import canonical_hook_event


CLAUDE_VERSION = "2.1.177"
WORKFLOW_FIELDS = {
    "name": "SUPPORTED", "description": "SUPPORTED", "context": "SUPPORTED", "agent": "SUPPORTED",
    "allowed-tools": "SUPPORTED", "argument-hint": "SUPPORTED", "model": "SUPPORTED", "effort": "SUPPORTED",
    "user-invocable": "SUPPORTED", "disable-model-invocation": "SUPPORTED", "paths": "SUPPORTED",
}
AGENT_FIELDS = {
    "name": "SUPPORTED", "description": "SUPPORTED", "model": "SUPPORTED", "tools": "SUPPORTED",
    "skills": "SUPPORTED", "memory": "SUPPORTED", "mcpServers": "SUPPORTED", "background": "SUPPORTED",
    "isolation": "SUPPORTED", "permissionMode": "DEGRADED", "worktree": "SUPPORTED",
}
PLUGIN_FIELDS = {
    "$schema": "SUPPORTED",
    "name": "SUPPORTED", "version": "SUPPORTED", "description": "SUPPORTED", "author": "SUPPORTED",
    "skills": "SUPPORTED", "commands": "SUPPORTED", "agents": "SUPPORTED", "hooks": "SUPPORTED",
    "mcpServers": "SUPPORTED", "lspServers": "DEGRADED", "monitors": "SUPPORTED", "bin": "DEGRADED",
    "settings": "SUPPORTED",
}
CLAUDE_FIELD_INVENTORY = {
    **{field: "OBSERVED" for field in WORKFLOW_FIELDS},
    **{field: "OBSERVED" for field in AGENT_FIELDS},
    **{field: "OBSERVED" for field in PLUGIN_FIELDS},
    **{field: "OBSERVED" for field in ("hooks", "mcpServers", "permissions", "enabledPlugins", "env",
        "phases", "whenToUse", "scriptPath", "args", "resumeFromRunId", "command", "persistent", "timeout",
        "routing", "identity", "pairing", "type", "args", "url", "headers", "oauth", "enabled",
        "authCommand", "headersHelper", "async", "decision", "statusMessage", "objective",
        "completionConditions", "budget", "deadline", "blockerPolicy", "stopPolicy")},
}


class ClaudeFormatAdapter:
    def describe(self) -> AdapterDescriptor:
        return AdapterDescriptor(AdapterCategory.FORMAT, "claude-code", CLAUDE_VERSION,
                                 frozenset({"skill", "command", "agent", "plugin", "hook", "mcp", "workflow", "monitor", "channel"}))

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
        for instruction in sorted(root.rglob("CLAUDE.md")):
            relative = instruction.relative_to(root)
            if any(part.startswith(".") for part in relative.parts[:-1]):
                continue
            rel = relative.as_posix()
            files[rel] = instruction.read_bytes()
            depth = len(relative.parts) - 1
            scope_path = instruction.parent.relative_to(root).as_posix()
            if scope_path == ".":
                scope_path = "root"
            source = _source(root, instruction, "project", 30 + depth)
            components.append(WorkflowSpec(
                name="project-instructions" if depth == 0 else f"instructions-{scope_path}", namespace="claude",
                instructions=instruction.read_text(encoding="utf-8"),
                attributes={
                    "declaration_type": "instructions", "path_depth": depth,
                    "scope_path": scope_path,
                }, sources=(source,),
            ))
            reports.append(FieldReport(
                rel, "content", "SUPPORTED", CLAUDE_VERSION,
                "compiled as hierarchical scoped instructions",
            ))

        rules_dir = root / ".claude" / "rules"
        if rules_dir.exists():
            for path in sorted(rules_dir.rglob("*.md")):
                rel = path.relative_to(root).as_posix(); files[rel] = path.read_bytes()
                document = read_markdown_document(path)
                tracker = FieldTracker("claude", CLAUDE_VERSION, rel, {"paths": "SUPPORTED"})
                known, unknown = tracker.consume(document.metadata); reports.extend(tracker.reports)
                components.append(WorkflowSpec(
                    name=f"rule-{path.stem}", namespace="claude", instructions=document.body.strip(),
                    attributes={"declaration_type": "rule", "paths": known.get("paths", [])},
                    sources=(_source(root, path, "project", 31),), extensions={"claude": {"unknown": unknown}},
                ))

        settings_path = root / ".claude" / "settings.json"
        if settings_path.is_file():
            settings = _json(settings_path, diagnostics); rel = settings_path.relative_to(root).as_posix(); files[rel] = settings_path.read_bytes()
            tracker = FieldTracker("claude", CLAUDE_VERSION, rel, {
                "hooks": "SUPPORTED", "mcpServers": "SUPPORTED", "permissions": "SUPPORTED",
                "enabledPlugins": "SUPPORTED", "env": "SUPPORTED", "model": "SUPPORTED",
            })
            known, unknown = tracker.consume(settings); reports.extend(tracker.reports)
            self._compile_hooks({"hooks": known.get("hooks", {})}, root, settings_path, components, reports)
            self._compile_mcp(known.get("mcpServers"), root, settings_path, components, reports)
            components.append(WorkflowSpec(
                name="settings", namespace="claude", attributes={"declaration_type": "settings", **known},
                sources=(_source(root, settings_path, "project", 30),), extensions={"claude": {"unknown": unknown}},
            ))

        markdown_specs = [
            (root / ".claude" / "skills", "SKILL.md", "skill"),
            (root / "skills", "SKILL.md", "skill"),
            (root / ".claude" / "commands", "*.md", "command"),
        ]
        for directory, pattern, declaration_type in markdown_specs:
            if not directory.exists():
                continue
            for path in sorted(directory.rglob(pattern)):
                files[path.relative_to(root).as_posix()] = path.read_bytes()
                document = read_markdown_document(path)
                tracker = FieldTracker("claude", CLAUDE_VERSION, path.relative_to(root).as_posix(), WORKFLOW_FIELDS)
                known, unknown = tracker.consume(document.metadata)
                reports.extend(tracker.reports)
                name = str(known.get("name") or (path.parent.name if path.name == "SKILL.md" else path.stem))
                supporting = [item.relative_to(path.parent).as_posix() for item in sorted(path.parent.rglob("*"))
                              if item.is_file() and item != path]
                components.append(WorkflowSpec(
                    name=name, namespace="claude", instructions=document.body.strip(),
                    parameters={"argument_hint": known.get("argument-hint")},
                    invocation_policy={"context": known.get("context"), "user_invocable": known.get("user-invocable"),
                                       "model_invocable": not bool(known.get("disable-model-invocation", False))},
                    attributes={"declaration_type": declaration_type, "description": known.get("description"),
                                "agent": known.get("agent"), "allowed_tools": known.get("allowed-tools", []),
                                "model": known.get("model"), "effort": known.get("effort"),
                                "paths": known.get("paths", []), "supporting_files": supporting},
                    sources=(_source(root, path, "project", 30),),
                    extensions={"claude": {"unknown": unknown}},
                ))

        agent_dir = root / ".claude" / "agents"
        if agent_dir.exists():
            for path in sorted(agent_dir.rglob("*.md")):
                files[path.relative_to(root).as_posix()] = path.read_bytes()
                document = read_markdown_document(path)
                tracker = FieldTracker("claude", CLAUDE_VERSION, path.relative_to(root).as_posix(), AGENT_FIELDS)
                known, unknown = tracker.consume(document.metadata); reports.extend(tracker.reports)
                components.append(AgentSpec(
                    name=str(known.get("name") or path.stem), namespace="claude", instructions=document.body.strip(),
                    model_requirement={"model": known.get("model")}, tools=tuple(_list(known.get("tools"))),
                    skills=tuple(_list(known.get("skills"))), memory={"scope": known.get("memory")},
                    mcp_servers=tuple(_list(known.get("mcpServers"))),
                    lifecycle={"background": bool(known.get("background")), "isolation": known.get("isolation"),
                               "worktree": known.get("worktree")},
                    sources=(_source(root, path, "project", 30),), extensions={"claude": {"unknown": unknown}},
                ))

        manifest_path = root / ".claude-plugin" / "plugin.json"
        if manifest_path.is_file():
            manifest = _json(manifest_path, diagnostics); files[manifest_path.relative_to(root).as_posix()] = manifest_path.read_bytes()
            tracker = FieldTracker("claude", CLAUDE_VERSION, manifest_path.relative_to(root).as_posix(), PLUGIN_FIELDS)
            known, unknown = tracker.consume(manifest); reports.extend(tracker.reports)
            components.append(PluginSpec(
                name=str(known.get("name") or root.name), namespace="claude", version=str(known.get("version") or ""),
                components=tuple(field for field in ("skills", "commands", "agents", "hooks", "mcpServers", "monitors", "bin") if field in known),
                attributes={key: value for key, value in known.items() if key not in {"name", "version"}},
                sources=(_source(root, manifest_path, "plugin", 20),), extensions={"claude": {"unknown": unknown}},
            ))
            self._validate_component_paths(
                known, ("skills", "commands", "agents", "hooks", "monitors", "bin"),
                root, manifest_path, diagnostics,
            )
            self._compile_mcp(known.get("mcpServers"), root, manifest_path, components, reports)

        for hooks_path in (root / "hooks.json", root / ".claude" / "hooks" / "hooks.json"):
            if hooks_path.is_file():
                self._compile_hooks(_json(hooks_path, diagnostics), root, hooks_path, components, reports)
                files[hooks_path.relative_to(root).as_posix()] = hooks_path.read_bytes()
        mcp_path = root / ".mcp.json"
        if mcp_path.is_file():
            payload = _json(mcp_path, diagnostics); files[mcp_path.relative_to(root).as_posix()] = mcp_path.read_bytes()
            self._compile_mcp(payload.get("mcpServers"), root, mcp_path, components, reports)

        workflow_dir = root / ".claude" / "workflows"
        if workflow_dir.exists():
            for path in sorted(workflow_dir.glob("*.js")):
                rel = path.relative_to(root).as_posix()
                script = path.read_text(encoding="utf-8")
                files[rel] = path.read_bytes()
                payload = _workflow_meta(script, rel, diagnostics)
                if not payload:
                    continue
                tracker = FieldTracker("claude", CLAUDE_VERSION, path.relative_to(root).as_posix(),
                                       {"name": "SUPPORTED", "description": "SUPPORTED",
                                        "whenToUse": "SUPPORTED", "phases": "SUPPORTED"})
                known, unknown = tracker.consume(payload); reports.extend(tracker.reports)
                components.append(WorkflowGraph(
                    name=str(known.get("name") or path.stem), namespace="claude",
                    nodes=tuple(known.get("phases") or ()), edges=(), cache_policy={},
                    attributes={"description": known.get("description"),
                                "when_to_use": known.get("whenToUse"), "script_path": rel,
                                "script": script, "args": True, "resume_from_run_id": True},
                    sources=(_source(root, path, "project", 30),), extensions={"claude": {"unknown": unknown}},
                ))
        self._compile_named_list(root / ".claude" / "monitors.json", "monitors", MonitorSpec, root, components, reports, diagnostics, files)
        self._compile_named_list(root / ".claude" / "channels.json", "channels", ChannelSpec, root, components, reports, diagnostics, files)
        self._compile_goals(root / ".claude" / "goals.json", root, components, reports, diagnostics, files)
        complete = complete_field_inventory(tuple(reports), vendor="claude", version=CLAUDE_VERSION,
                                            inventory=CLAUDE_FIELD_INVENTORY)
        return FormatCompilation(tuple(components), complete, tuple(diagnostics), snapshot_hash(files), ())

    def _compile_mcp(self, value, root, path, components, reports):
        if not isinstance(value, dict): return
        for name, config in sorted(value.items()):
            config = config if isinstance(config, dict) else {"value": config}
            tracker = FieldTracker("claude", CLAUDE_VERSION, path.relative_to(root).as_posix(),
                                   {"type": "SUPPORTED", "command": "SUPPORTED", "args": "SUPPORTED", "env": "SUPPORTED",
                                    "url": "SUPPORTED", "headers": "SUPPORTED", "oauth": "SUPPORTED", "enabled": "SUPPORTED",
                                    "authCommand": "SUPPORTED", "headersHelper": "SUPPORTED"})
            known, unknown = tracker.consume(config); reports.extend(tracker.reports)
            components.append(ToolProviderSpec(name=str(name), namespace="claude", provider_type="mcp",
                transport=known, sources=(_source(root, path, "project", 30),), extensions={"claude": {"unknown": unknown}}))

    def _compile_hooks(self, payload, root, path, components, reports):
        hooks = payload.get("hooks", payload) if isinstance(payload, dict) else {}
        if not isinstance(hooks, dict): return
        for event, groups in hooks.items():
            reports.append(FieldReport(path.relative_to(root).as_posix(), str(event), "SUPPORTED", CLAUDE_VERSION, "compiled hook event"))
            for index, group in enumerate(groups if isinstance(groups, list) else [groups]):
                if not isinstance(group, dict): continue
                for handler_index, handler in enumerate(group.get("hooks", [group])):
                    handler = handler if isinstance(handler, dict) else {"command": handler}
                    components.append(HookSpec(name=f"{event}-{index}-{handler_index}", namespace="claude", event=str(event),
                        matcher={"value": group.get("matcher")}, handler=handler, timeout_seconds=handler.get("timeout"),
                        decision_policy={key: handler[key] for key in ("async", "decision", "statusMessage") if key in handler},
                        attributes={"canonical_event": canonical_hook_event("claude", str(event))},
                        sources=(_source(root, path, "project", 30),)))

    def _compile_goals(self, path, root, components, reports, diagnostics, files):
        if not path.is_file():
            return
        payload = _json(path, diagnostics)
        files[path.relative_to(root).as_posix()] = path.read_bytes()
        for item in payload.get("goals", []) if isinstance(payload, dict) else []:
            if not isinstance(item, dict):
                continue
            tracker = FieldTracker("claude", CLAUDE_VERSION, path.relative_to(root).as_posix(), {
                "name": "SUPPORTED", "objective": "SUPPORTED", "completionConditions": "SUPPORTED",
                "budget": "SUPPORTED", "deadline": "SUPPORTED", "blockerPolicy": "SUPPORTED",
                "stopPolicy": "SUPPORTED",
            })
            known, unknown = tracker.consume(item)
            reports.extend(tracker.reports)
            components.append(GoalSpec(
                name=str(known.get("name") or "goal"), namespace="claude",
                objective=str(known.get("objective") or ""),
                completion_conditions=tuple(known.get("completionConditions") or ()),
                budget=known.get("budget") or {}, deadline=known.get("deadline"),
                blocker_policy=known.get("blockerPolicy") or {}, stop_policy=known.get("stopPolicy") or {},
                sources=(_source(root, path, "project", 30),),
                extensions={"claude": {"unknown": unknown}},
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

    def _compile_named_list(self, path, key, model, root, components, reports, diagnostics, files):
        if not path.is_file(): return
        payload = _json(path, diagnostics); files[path.relative_to(root).as_posix()] = path.read_bytes()
        for item in payload.get(key, []) if isinstance(payload, dict) else []:
            if not isinstance(item, dict): continue
            tracker = FieldTracker("claude", CLAUDE_VERSION, path.relative_to(root).as_posix(),
                {"name": "SUPPORTED", "command": "SUPPORTED", "persistent": "SUPPORTED", "timeout": "SUPPORTED",
                 "routing": "SUPPORTED", "identity": "SUPPORTED", "pairing": "SUPPORTED"})
            known, unknown = tracker.consume(item); reports.extend(tracker.reports)
            common = {"name": str(known.get("name") or key), "namespace": "claude", "sources": (_source(root, path, "project", 30),),
                      "extensions": {"claude": {"unknown": unknown}}}
            if model is MonitorSpec:
                components.append(model(command=tuple(_list(known.get("command"))), persistent=bool(known.get("persistent")),
                                        timeout_seconds=known.get("timeout"), **common))
            else:
                components.append(model(routing=known.get("routing") or {}, identity=known.get("identity") or {},
                                        pairing=known.get("pairing") or {}, **common))


def _source(root, path, scope, priority):
    return ComponentSource("claude", path.relative_to(root).as_posix(), scope, CLAUDE_VERSION, priority)

def _list(value):
    if value is None: return []
    return list(value) if isinstance(value, (list, tuple)) else [str(value)]

def _json(path, diagnostics):
    try: return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        diagnostics.append(FormatDiagnostic("PARSE_ERROR", str(path), str(exc))); return {}


def _workflow_meta(script, source, diagnostics):
    marker = "export const meta"
    start = script.find(marker)
    if start < 0 or script[:start].strip():
        diagnostics.append(FormatDiagnostic(
            "WORKFLOW_META_ERROR", source,
            "workflow must begin with export const meta",
        ))
        return {}
    equals = script.find("=", start + len(marker))
    opening = script.find("{", equals + 1)
    if equals < 0 or opening < 0:
        diagnostics.append(FormatDiagnostic("WORKFLOW_META_ERROR", source, "workflow meta object is missing"))
        return {}
    closing = _balanced_object_end(script, opening)
    if closing < 0:
        diagnostics.append(FormatDiagnostic("WORKFLOW_META_ERROR", source, "workflow meta object is unclosed"))
        return {}
    node = shutil.which("node")
    if not node:
        diagnostics.append(FormatDiagnostic("WORKFLOW_META_ERROR", source, "Node.js is required to parse workflow meta"))
        return {}
    expression = script[opening:closing + 1]
    program = (
        "const vm=require('node:vm');"
        "const value=vm.runInNewContext(process.argv[1],Object.create(null),"
        "{timeout:1000,contextCodeGeneration:{strings:false,wasm:false}});"
        "process.stdout.write(JSON.stringify(value));"
    )
    try:
        completed = subprocess.run(
            [node, "-e", program, f"({expression})"], text=True, capture_output=True,
            timeout=3, check=False,
        )
    except subprocess.TimeoutExpired:
        diagnostics.append(FormatDiagnostic(
            "WORKFLOW_META_ERROR", source, "workflow meta evaluation timed out",
        ))
        return {}
    if completed.returncode != 0:
        diagnostics.append(FormatDiagnostic(
            "WORKFLOW_META_ERROR", source, (completed.stderr or "workflow meta parse failed").strip()[:1000],
        ))
        return {}
    try:
        value = json.loads(completed.stdout)
    except (TypeError, ValueError) as exc:
        diagnostics.append(FormatDiagnostic("WORKFLOW_META_ERROR", source, str(exc)))
        return {}
    if not isinstance(value, dict):
        diagnostics.append(FormatDiagnostic("WORKFLOW_META_ERROR", source, "workflow meta must be an object"))
        return {}
    return value


def _balanced_object_end(text, opening):
    depth = 0
    quote = ""
    escaped = False
    for index in range(opening, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {"'", '"', "`"}:
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1
