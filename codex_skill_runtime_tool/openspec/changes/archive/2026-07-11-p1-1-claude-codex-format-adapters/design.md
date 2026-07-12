## Context

The runtime must accept pure Claude, pure Codex, runtime-native, and hybrid components. Format identity is
source metadata, not an exclusive project type. Public/observed behavior is frozen at Claude Code 2.1.177
and Codex CLI/app-server 0.142.4; Codex stable schema has 267 files and experimental has 335.

## Goals / Non-Goals

**Goals:** lossless parsing, field support reports, scope/precedence/provenance, stable diagnostics,
supporting assets/scripts, mixed merge, and local black-box observable differentials.

**Non-Goals:** copy private prompts/source, implement provider/host execution (P1.2), execute workflows/teams
(P1.3), marketplace network install/update (P1.4), or mark experimental methods stable.

## Decisions

### Adapter output

Each adapter returns `FormatCompilation(components, field_reports, diagnostics, source_snapshot_hash)`.
`FieldReport` uses `SUPPORTED`, `DEGRADED`, or `UNSUPPORTED`, records source/version/path/value reason, and
is emitted for every known or encountered field. Unknown values remain under `extensions.<vendor>.unknown`.

### Claude declarations

Discovery covers CLAUDE.md/rules/settings scopes, `.claude/skills` and root skills, Markdown commands,
agents, `.claude-plugin/plugin.json`, hooks, `.mcp.json`/settings MCP, workflow/monitor/channel declarations,
supporting files/scripts/assets, dynamic context, `context: fork`, worktree/background/memory/tool metadata,
and plugin namespaces. Version-observed CLI-only features receive format records even when execution waits.

### Codex declarations

Discovery covers AGENTS.md hierarchy, `SKILL.md`, `agents/openai.yaml`, `.codex/config.toml`, profiles,
requirements, `.codex-plugin/plugin.json`, skills/hooks/MCP/apps/interfaces/connectors, plugin metadata, and
stable app-server declarations. Experimental schema fields are tagged `EXPERIMENTAL` and never satisfy a
stable requirement without fallback.

### Scope and precedence

Sources carry `managed/user/project/local/plugin`, path depth, explicit priority, enabled state, and version.
Adapters do not silently collapse conflicting scalar declarations. Mixed compiler delegates compatible
union/conflicts to Runtime IR merge and retains every source.

### Execution plan

Planner emits per-component `NATIVE`, `RUNTIME`, `DEGRADED`, or `UNSUPPORTED` based on host/provider/tool
capability inputs. A session snapshot hash freezes components, reports, diagnostics, versions, and plan.

### Differential verification

Golden fixtures assert complete normalized IR. Local black-box probes use `claude --help/version/plugin/mcp`
and `codex app-server generate-json-schema`, plugin/skill discovery where callable, and normalize path/time/
ordering. No network marketplace mutation is required. Environment-blocked probes stay explicit, never pass.

## Error Handling

Malformed declaration creates source-located diagnostic and an unsupported component/report; no partial
first-wins. Duplicate canonical identity merges or conflicts deterministically. Missing referenced files,
unsupported fields, disabled components, and experimental dependencies remain observable.

## Migration And Rollback

Adapters are additive. Discovery service can run beside legacy loader and compare snapshots. Rollback
disables new service and returns to legacy facade; source repositories and persisted sessions are unchanged.

## Test Strategy

- Versioned Claude/Codex golden fixtures, malformed/unknown/disabled/scope cases.
- Field coverage test: every encountered field has a report and unknown fields round-trip.
- Mixed complement/duplicate/conflict/permutation and execution-plan contract tests.
- Local Claude/Codex differential probes with explicit skips prohibited for required local binaries.
- Legacy 57 test regression and clean standalone fixture root.
