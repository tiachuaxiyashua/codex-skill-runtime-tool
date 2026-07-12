# P1.1 Claude/Codex Format Adapter Evidence

## Scope

- Targets: `P1-02`, `P1-03`, `P1-04`
- Capabilities: `FMT-01` through `FMT-18`, `HOK-01` through `HOK-06`
- Versions: Claude Code 2.1.177, Codex CLI/app-server 0.142.4 stable and experimental, Python 3.9.6
- Branch: `feat/universal-runtime-p1`
- Commit: WORKTREE while active

## Baseline

P1.0 archived as four OpenSpec changes; `openspec validate --all --strict` exited 0 with 4/4 specs. Codex
stable schema generated 267 files and experimental 335. Claude `--help` exposes skills/plugins/hooks/MCP,
workflows, background agents, brief channel, remote control, worktree/tmux, resume/fork, safe and bare modes.
OpenAI manual helper returned HTTP 403; user-authorized `openaiDeveloperDocs` MCP was installed and enabled,
but current-thread tools require restart, so local schema remains direct version evidence for this change.

## TDD / PDCA

### Cycle 1: Missing declaration contracts

- New tests first failed because Goal declarations were absent, hook decision/async metadata was dropped,
  MCP helper fields were unknown, missing plugin paths had no diagnostics, Codex had no experimental field
  inventory, and mixed compilation discarded adapter diagnostics.
- Added lossless mappings, explicit missing/escaping path diagnostics, distinct experimental reports, input
  scope/priority/enabled provenance, and format diagnostics in the deterministic plan snapshot.

### Cycle 2: Disabled execution and versioned fixtures

- A disabled source was initially planned as `NATIVE`; the RED contract now requires `UNSUPPORTED` with
  `component.enabled`. Planner was fixed without hiding the component from compatibility reporting.
- Versioned fixture/golden tests first exposed an unstable root `AGENTS.md` identity (`instructions-.`) and
  a misordered golden. Root identity is now `instructions-root`; normalized snapshots are deterministic.

### Cycle 3: Real CLI differential

- Claude `plugin validate --strict` first rejected the combined project/plugin fixture. Project and plugin
  scopes are now separate fixtures, and the plugin uses the current array-shaped component schema.
- Codex app-server initially found no arbitrary `skills/` root. The test now uses the public
  `skills/extraRoots/set` contract, then verifies `skills/list` name, description, interface, scope, and
  enabled state against adapter output. Extra roots are correctly observed as `user` scope.
- A temporary Claude scaffold created by the probe under `~/.claude/skills/fixture` was inspected and
  removed in the same cycle; no user environment fixture remains.

### Cycle 4: Installed-package portability

- The first clean-venv smoke installed `0.3.0` but failed importing a stable schema accessor because
  `runtime.schemas` was only a namespace data directory. A RED unit test led to a package API for validated
  schema resource names; the runtime fallback now delegates to that API.
- The next smoke reached `skill-runtime --version` and failed because a subcommand was mandatory. A RED CLI
  test added the standard global version action. The final clean build/install/import/resource/version smoke
  exited 0.

## Final Verification

| Command | Exit | Result |
|---|---:|---|
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/differential -v` | 0 | 20 Claude/Codex fixture, field, CLI and app-server differential tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/contract -v` | 0 | 4 mixed merge/planner/diagnostic contracts passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -v` | 0 | 37 unit tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/integration -v` | 0 | 16 transactional integration tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/characterization -v` | 0 | 2 fail-closed characterization tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/soak -p 'test_twenty_sessions.py' -v` | 0 | Fast 20-session fault workload passed. |
| `python3 -m compileall -q codex-skill-runtime-core/runtime codex-skill-runtime-core/tests scripts` | 0 | Runtime, tests, and governance scripts compile. |
| `python3 scripts/capability_catalog.py validate` | 0 | 158 capabilities valid. |
| `python3 scripts/generate_capability_docs.py --check` | 0 | Generated target/page views current. |
| `openspec validate p1-1-claude-codex-format-adapters --strict` | 0 | Change valid. |
| `python3 scripts/validate_change_evidence.py p1-1-claude-codex-format-adapters` | 0 | Evidence valid. |
| `python3 -B codex-skill-runtime-core/core_cli.py --runtime-env config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`; 3 existing environment skips. |
| clean venv build/install/import/resource/`--version` smoke | 0 | Installed `universal-agent-runtime 0.3.0`; both adapters and packaged schema resolved. |

## Maturity Decision

- `FMT-02` advances to `SUPPORTED`: public versioned fixtures, real Claude validation, real Codex
  app-server discovery, supporting files, deterministic duplicate/conflict behavior, and mixed union pass.
- `FMT-03` advances to `SUPPORTED`: frozen field inventories, Codex interface equality, scope/enabled
  provenance, unknown round-trip, and stable/experimental separation pass.
- Other `FMT-*` and `HOK-*` stay `PARTIAL` or `MISSING`. Parsing declarations does not prove command
  invocation, plugin lifecycle, live MCP handshake, hook execution semantics, Workflow/Monitor/Channel
  execution, Apps authorization, or marketplace rollback.

## Unresolved Gaps

- Provider/host execution is P1.2; MCP and high-level execution backends are P1.3; marketplace lifecycle is
  later product work. Their catalog acceptance statements are deliberately not satisfied here.
- Codex app-server emits a remote plugin catalog authentication warning under API-key auth; the local
  fixture discovery response remains successful and deterministic.
- Three environment-dependent legacy tests remain explicit skips and are not release evidence.

Delivery artifact: `dist/universal_agent_runtime-0.3.0-py3-none-any.whl`, SHA-256
`2f698a41ede6c3bbd224a38ffcb221bb032fbd9921e595b6f80d4401030a67b9`.

## Rollback

Disable the additive discovery/compiler service and retain legacy loader facade. No source repository or
session migration is performed by this change.
