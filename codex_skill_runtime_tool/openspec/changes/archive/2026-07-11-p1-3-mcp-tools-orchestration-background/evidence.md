# P1.3 MCP, Tools, Orchestration, and Background Evidence

## Scope

- Targets: `P1-13`, `P1-14`
- Capabilities: `MCP-01` through `MCP-18`, `ORC-01` through `ORC-11`, `BG-01` through `BG-07`,
  `TLS-01` through `TLS-11`
- Versions: MCP 2025-03-26 and 2025-11-25, Runtime IR v1, SQLite schema v4, Python 3.9.6
- Branch: `feat/universal-runtime-p1`
- Commit: WORKTREE while active

## Baseline

P1.2 adds providers, hosts and continuous sessions. Legacy MCP reconnects per method and lacks several
standard families; high-level mechanisms are declarations or compatibility-file emulations.

## TDD / PDCA

Baseline command `openspec validate p1-3-mcp-tools-orchestration-background --strict` exited 0.

### Cycle 1: Stateful protocol and executable mechanisms

- Contract tests first failed because no stateful MCP package or ToolProvider contract existed. Added one
  negotiated stdio session, sampling/elicitation/roots handlers, tools/resources/prompts/completion/tasks,
  progress notifications, Browser and virtual Computer providers.
- Integration tests first failed because orchestration state did not exist. Added additive schema v3/v4,
  Workflow, Team, Goal, Monitor, Channel and Automation services.
- Full discovery exposed three stale schema assertions (`2/3` versus current `4`); tests now assert current
  schema while retaining targeted v2/v3 table and legacy-row checks.

### Cycle 2: Recovery, bounded work and compatibility

- RED tests added protocol rejection, bounded notifications, resources templates/subscription/logging,
  runtime/MCP facades, Workflow cache and parallelism, Monitor/Automation restart and timezone/missed-run.
- Workflow initially changed the legacy handler input shape while adding static inputs. A regression test
  caught it; dependency maps remain unchanged and static inputs use `_runtime_inputs`.
- MCP supervision now restarts a killed stdio peer with bounded exponential backoff only for explicitly
  idempotent requests. Non-idempotent tool calls are never replayed.
- Supervisor restart cannot reattach inherited stdout pipes. Such Monitor rows close as `LOST` instead of
  remaining falsely `RUNNING`; interrupted Automation runs close as `FAILED` and release their claim.

### Cycle 3: Terminal races and lifecycle completeness

- Added pagination/list-change/unknown-metadata contracts and an SQLite-backed MCP task ledger. Concurrent
  completion/cancel commits exactly one terminal projection.
- Added Workflow cache invalidation, two-worker bounded parallelism, Team replacement/close, Goal deadline
  and blocker policies, and 20-thread Channel dedup/offset ordering.
- Capability status is conservative: reference Computer is `EMULATED`; Runtime-as-MCP, native host UI,
  real browser/computer/image/LSP, and P1.4 reverse invocation remain unclaimed.

## Final Verification

| Command | Exit | Result |
|---|---:|---|
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -v` | 0 | 40 unit tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/contract -v` | 0 | 36 provider/host/MCP/tool contracts passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/integration -v` | 0 | 37 state/session/orchestration/background integration tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/differential -v` | 0 | 22 Claude/Codex differential tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/characterization -v` | 0 | 2 fail-closed probes passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/soak -v` | 0 | Fixed 20-session workload passed. |
| `python3 -m compileall -q codex-skill-runtime-core/runtime codex-skill-runtime-core/tests` | 0 | Runtime and tests compile. |
| `python3 scripts/capability_catalog.py validate` | 0 | 158 capabilities valid. |
| `python3 scripts/generate_capability_docs.py --check` | 0 | Generated views current before maturity update. |
| `openspec validate p1-3-mcp-tools-orchestration-background --strict` | 0 | Change valid. |
| `python3 -B codex-skill-runtime-core/core_cli.py --runtime-env config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`; 3 environment skips remain non-release evidence. |
| clean venv install/`--version`/P1.3 public import smoke | 0 | Installed `universal-agent-runtime 0.5.0`; MCP, ToolProvider and orchestration public imports resolved. |

## Maturity Decision

- Runtime Workflow cache/resume/parallel, Goal evidence/deadline/blocker, Channel dedup/offset/replay,
  stateful MCP metadata and Custom ToolProvider have executable evidence.
- Virtual Computer is a portable reference backend, not proof of Codex/Claude native Computer Use.
- Monitor restart is fail-closed recovery (`LOST`), not seamless process adoption.
- Runtime-as-MCP, reverse host invocation and background result round-trip remain P1.4.

## Rollback

Disable additive v3/v4 services and preserve legacy MCP/tool/worker facades plus all persisted rows/artifacts.

Delivery artifact: `dist/universal_agent_runtime-0.5.0-py3-none-any.whl`, SHA-256
`2bd29eeedaddf7690e2753369b462c1b20ad7bbcc7c8ecf5636dec053365b5ad`.
