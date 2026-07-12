# P1.6 Phase-One Gap Closure Evidence

## Scope

- Targets: `P1-02`, `P1-03`, `P1-05`, `P1-06`, `P1-11`, `P1-12`, `P1-13`
- Capabilities: `FMT-09`, `FMT-10`, `FMT-14`, `FMT-15`, `FMT-16`, `FMT-18`, `HOK-05`,
  `MCP-18`, `PRV-03`, `HST-05`, `HST-06`, `HST-07`, `HST-10`, `PRD-04`
- Branch: `feat/universal-runtime-p1`
- Commit: WORKTREE while active

## TDD / PDCA

### Cycle 1: Executable closure inventory

- RED: `test_phase_closure_report_lists_exact_phase_one_missing_capabilities` failed because no phase report
  API existed.
- GREEN: `phase_closure_report` and `capability_catalog.py phase-report --phase P1` now select milestones
  deterministically and report 150 phase-one capabilities with 14 exact `MISSING` IDs.

### Cycle 2: Transactional plugin lifecycle

- RED: install failed because lifecycle services did not exist. The first GREEN run found a six-column state
  table receiving five values; the transaction was corrected and restart rollback passed.
- A second RED proved an enabled dependent did not prevent disabling its dependency. Disable and uninstall
  now reject enabled reverse dependencies in the same write transaction.
- Install, authorization, enable/disable, upgrade, rollback and uninstall audit history survives restart.

### Cycle 3: Durable asynchronous hooks

- RED: no persisted asynchronous hook service existed.
- GREEN: dispatch is idempotent, claims use lease fencing, expired work is re-queued after restart,
  correlation IDs survive, and cancellation rejects late completion.

### Cycle 4: MCP Apps and production composition

- RED: no MCP Apps projection existed and the production composition did not own the new services.
- GREEN: tool `_meta` binds UI resources, messages and artifact references. UI and headless projections keep
  the same successful tool outcome; headless presentation is explicitly `DEGRADED`.
- The supported composition root now owns plugin lifecycle, asynchronous hooks and MCP Apps services.

### Cycle 5: Catalog reconciliation

- The phase report now returns 150 phase-one capabilities and `MISSING=0`.
- All fourteen audited capabilities are now `PARTIAL`, not `VERIFIED`. Plugin lifecycle still needs real
  package/marketplace materialization and async hooks still need `HookDispatcher` worker integration. Other
  complete acceptances need an official provider, real user thread, host UI or Linux/Windows evidence.

### Cycle 6: Expert-review corrections

- Review found disable/uninstall could invalidate enabled dependents, upgrade/rollback could select versions
  with unavailable requirements, and uninstall prevented later reinstall. RED tests now cover reverse
  dependency rejection, current-package authorization, rollback preflight and history-preserving reinstall.
- Review found hook cancellation retained a stale lease and MCP UI resource failure could turn a successful
  tool call into an exception. Cancellation now releases its lease transactionally; UI failures produce a
  `DEGRADED` presentation while preserving the tool outcome.
- Review found MCP Apps was held by composition but not injected into provider creation. The production
  composition now exposes one MCP provider factory bound to its negotiated Apps bridge.
- Review rejected over-promotion: Plugin lifecycle and async Hook remain `PARTIAL` until real marketplace
  materialization and `HookDispatcher` worker integration are implemented.

## Verification

All commands below exited 0 unless explicitly listed as an external blocker.

| Command | Exit | Result |
|---|---:|---|
| `python3 codex-skill-runtime-core/core_cli.py release-gate` | 0 | 55 unit, 44 contract, 68 integration, 2 characterization, 17 e2e and 5 release tests passed (191 total). |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/differential -v` | 0 | 22 frozen Claude Code 2.1.177 and Codex 0.142.4 differential tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/soak -v` | 0 | Fixed 20-session workload with worker recovery passed. |
| `python3 -B codex-skill-runtime-core/core_cli.py --runtime-env config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`; three environment-only checks were explicit SKIP. |
| `python3 benchmarks/run_runtime_benchmark.py --output test-results/runtime-benchmark.json` | 0 | Context reduction 82.00%, compression savings 97.05%, semantic correctness 100%, event p95 2.64 ms. |
| `python3 -m compileall -q codex-skill-runtime-core/runtime codex-skill-runtime-core/tests scripts benchmarks` | 0 | Runtime, tests and tooling compile. |
| `openspec validate --all --strict --no-interactive` | 0 | Ten specs/changes passed. |
| `python3 scripts/capability_catalog.py validate` and generated-view check | 0 | 158 entries valid; P1 has 150 entries and zero `MISSING`; views current. |
| `python3 -m pip wheel --no-deps --no-build-isolation --wheel-dir dist ./codex-skill-runtime-core` | 0 | Built `1.0.0` wheel including schema v7 and all new services. |
| clean venv import/doctor/Runtime MCP smoke | 0 | Version 1.0.0, schema 7, five v7 tables, doctor 6 PASS and eight MCP tools. |
| clean venv `1.0.0 -> 0.5.0 -> 1.0.0` | 0 | CLI versions changed and restored as expected. |
| Claude plugin strict validator and two official Skill quick validators | 0 | Plugin manifest and both runtime Skills valid. |

Wheel: `dist/universal_agent_runtime-1.0.0-py3-none-any.whl`; SHA-256
`74e1a5a0101944b76da3bb3dde1c8e0c9e4eeb277326e4ab0864c4e7eccf2a2d`.

## Multi-dimensional expert review

Local trusted-macOS assessment after the final PDCA cycle:

| Dimension | Score | Evidence and remaining gap |
|---|---:|---|
| Functionality | 9.3/10 | P1 `MISSING=0`; marketplace materialization and async handler worker integration remain partial. |
| Frozen format compatibility | 8.8/10 | 22 differential tests pass; advanced live declaration/user-thread equivalence is still open. |
| Interaction and continuity | 9.3/10 | Native session/restart/fork/steer/cancel contracts pass; real reverse user-thread E2E is open. |
| Execution correctness | 9.8/10 | Fail-closed Outcome and new terminal/dependency races pass; arbitrary external side effects remain at-least-once. |
| 20-session reliability | 9.6/10 | Fixed fault-recovery soak passes; longer production soak and other OS evidence remain open. |
| Performance and extensibility | 9.3/10 | Frozen SLOs pass with 82% context and 97.05% result savings; legacy duplicate paths remain. |
| Testing and portability | 8.3/10 | 191 release + 22 differential + soak pass; Linux/Windows, live provider and 3 selftest environment gates remain. |
| Maintainability/productization | 8.8/10 | OpenSpec/catalog/schema/release/doctor rules are enforced; legacy large modules and duplicate context paths remain. |

Security and permission isolation are deferred by the approved phase scope and are not scored. No dimension is
reported as 10/10 because its target acceptance is not fully evidenced.

## External release gates

- Linux and Windows have CI definitions but no current-run evidence for this worktree.
- `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` are absent, so official live provider gates did not run.
- Real Codex App and Claude Code user-thread invocation, plus a real host UI presentation, were not captured.
- Plugin lifecycle does not yet materialize real marketplace packages, and the durable async hook ledger is
  not yet the execution backend used by `HookDispatcher` handlers.
- The legacy selftest still has three explicit environment SKIPs; none is used as release evidence.

These gates prevent formal cross-platform phase-one Close and prevent the affected capabilities from being
`VERIFIED`. They do not change the machine-derived statement that no phase-one capability is implementation-
absent.

## Rollback

Stop the runtime, back up DB/WAL/SHM and blobs, reinstall `0.5.0`, and restore the pre-upgrade database.
Do not allow an older binary to write schema v5-v7 state. Plugin, hook and app records are retained for
export before database restore.
