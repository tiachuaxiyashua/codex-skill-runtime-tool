## Why

Legacy discovery understands many Claude-shaped files but returns vendor dictionaries and silently selects
some duplicates. Codex `agents/openai.yaml`, `.codex-plugin/plugin.json`, AGENTS/config/requirements, apps,
and stable/experimental app-server differences are not compiled into the Runtime IR.

This change implements targets `P1-02`, `P1-03`, and `P1-04`, primarily capabilities `FMT-01` through
`FMT-18` and `HOK-01` through `HOK-06`.

## What Changes

- Add Claude Code 2.1.177 and Codex 0.142.4 format adapters.
- Compile Skill, Command, Agent, Plugin, Hook, MCP, instruction/config, workflow/monitor/channel, app, and
  interface declarations into Runtime IR with source provenance.
- Preserve unknown fields in vendor extensions and report every observed field as supported/degraded/unsupported.
- Keep Codex stable and experimental schemas in separate versioned fixture profiles.
- Add mixed component discovery/merge/planning without vendor-exclusive classification or silent first-wins.
- Add golden, contract, and local black-box differential fixtures.

## Capabilities

### New Capabilities

- `claude-format-adapter`: Claude Code 2.1.177 declarations to Runtime IR.
- `codex-format-adapter`: Codex 0.142.4 stable/experimental declarations to Runtime IR.
- `mixed-component-compiler`: Union, conflict, and execution-mode planning across declarations.

### Modified Capabilities

- `runtime-ir`: Uses deterministic identity, merge, diagnostics, and source metadata from P1.0-B.

## Impact

- New `runtime/adapters/formats/`, `runtime/services/`, fixture, differential, and contract tests.
- Legacy loaders remain facades until P1.4; no user source files are rewritten.
- Local Claude/Codex binaries are used only for fixture capture/differential verification.
