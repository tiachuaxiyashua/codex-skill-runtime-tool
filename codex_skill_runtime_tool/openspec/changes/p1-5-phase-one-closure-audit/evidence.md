# P1.5 Phase-One Closure Audit Evidence

## Scope

- Targets: `P1-01`, `P1-05`, `P1-06`, `P1-07`, `P1-11`, `P1-12`, `P1-14`
- Branch: `feat/universal-runtime-p1`
- Versions: Codex 0.142.4, Claude Code 2.1.177, MCP 2025-11-25, Python 3.9.6
- Commit: WORKTREE while active

## TDD / PDCA

### Cycle 1: Direct and nested Agent correctness

- RED proved direct Agent invocation stopped after an `action_required` response without executing a tool,
  and nested Agent invocation returned the child response as the parent result.
- GREEN routes direct and nested Agents through the structured action loop and ToolProvider registry.
- A second RED proved recursive delegation returned exit zero and parent/child evidence paths collided.
  Delegation is now depth-bounded, child failures propagate fail-closed, and Agent loop artifacts are namespaced.

### Cycle 2: Deterministic replay and provider routing

- RED tests established that no deterministic SQLite state replayer or capability-preserving provider router
  existed. The router now rejects fallbacks that lose required capabilities and reports optional degradation.
- State replay rebuilds canonical session/event/artifact state without repeating external side effects. A
  path-only artifact probe found an empty-digest failure and a missing-blob probe found partial target state.
  Both now close correctly: path-only artifacts replay without invented blobs and failed replay compensates
  the target session plus blob reference counts before rethrowing the original error.

### Cycle 3: Production composition and session lifecycle

- Added observable host capability snapshots, provider candidates/router, explicit session migration with
  capability preflight and rollback checkpoints, archive/restore/soft-delete, and Channel-to-active-session
  event routing. The supported composition root owns these services.
- Sequential migration, duplicate channel push, inactive session boundaries, archive restore and artifact
  preservation are covered by integration tests.

### Cycle 4: Catalog reconciliation

- Audit found archived evidence explicitly named `PRV-01`, `HST-01`, `SES-02`, `SES-07`, and `ORC-08` as
  directly proven while the catalog still marked them `MISSING`.
- An early mechanical catalog edit attached evidence to adjacent IDs. A RED catalog matrix test now binds
  maturity and evidence to exact capability IDs; it caught and prevented the drift before generation.
- The catalog now has 158 valid entries and generated views are current. Fourteen phase-one capabilities
  remain `MISSING`; none was promoted solely from a local fixture when its acceptance requires a live host,
  provider, UI or platform.

## Verification

All commands in the following table completed with exit 0.

| Command | Exit | Result |
|---|---:|---|
| `python3 codex-skill-runtime-core/core_cli.py release-gate` | 0 | 54 unit, 42 contract, 62 integration, 2 characterization, 17 E2E and 5 release tests passed (182 total). |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/differential -v` | 0 | 22 frozen Claude/Codex differential tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/soak -v` | 0 | Fixed 20-session workload with recovery passed. |
| `python3 -B codex-skill-runtime-core/core_cli.py --runtime-env config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`; 3 environment-dependent skips remain explicit. |
| `python3 benchmarks/run_runtime_benchmark.py --output test-results/runtime-benchmark.json` | 0 | Context reduction 82.00%, compression savings 97.05%, semantic correctness 100%, event p95 5.10 ms. |
| `python3 -m compileall -q codex-skill-runtime-core/runtime codex-skill-runtime-core/tests scripts benchmarks` | 0 | Runtime, tests and release tooling compile. |
| `openspec validate --all --strict --no-interactive` | 0 | 9 specs/changes passed. |
| `python3 scripts/capability_catalog.py validate` and generated-view check | 0 | 158 capabilities valid and generated views current. |
| Claude plugin strict validator and two Skill quick validators | 0 | Claude plugin and both runtime Skills valid. |
| clean venv install/doctor/MCP/N-1 rollback | 0 | CLI 1.0.0, schema 6, doctor 6 PASS, eight MCP tools and `1.0.0 -> 0.5.0 -> 1.0.0`. |

Final wheel: `dist/universal_agent_runtime-1.0.0-py3-none-any.whl`; SHA-256
`6b549811b9aec058cf0db46517f35f0e12c213ed3a703c706a03d45b0e86859c`.

## External gates

- Linux and Windows current-run evidence is unavailable.
- Official OpenAI Responses and Anthropic Messages live credentials are unavailable.
- Real Codex App and Claude Code user-thread invocation of the runtime bundles is unavailable.

These remain release blockers and are not inferred from local validators or fixture E2E.

## Maturity decision

The phase-one implementation is a trusted-content macOS release candidate, not a formally closed
cross-platform production release. Keep P1.4 and P1.5 active. The remaining `MISSING` inventory includes
Codex plugin lifecycle, Claude workflow/monitor/channel declaration live differentials, asynchronous hooks,
MCP Apps UI, official Anthropic live, three-host mixed equivalence, real Codex/Claude reverse user-thread E2E,
host UI parallel sessions, and Linux/Windows execution evidence.

## Multi-dimensional expert review

1. Formal phase-one Close is blocked by external platform/live-host/live-provider evidence and 14 catalog
   entries still marked `MISSING`.
2. Format completeness is strong at the frozen fixture/field-report layer, but plugin lifecycle and advanced
   Claude declarations still lack the requested real black-box execution evidence.
3. Runtime state replay is deterministic for observable SQLite state; arbitrary external side effects remain
   at-least-once and require component idempotency.
4. Legacy context/result/memory implementations remain alongside the new composition services, increasing
   maintenance cost until one path is retired.
5. Legacy selftest still depends on the configured repository layout; hermetic suites are portable, the old
   compatibility harness is not fully repository-independent.

Local trusted-macOS assessment: functionality 9.2/10, frozen format compatibility 8.7/10,
interaction/continuity 9.3/10, execution correctness 9.7/10, 20-session reliability 9.6/10,
performance/extensibility 9.2/10, testing/portability 8.2/10, maintainability/productization 8.7/10.
Security and permission isolation remain intentionally deferred and are not scored.
