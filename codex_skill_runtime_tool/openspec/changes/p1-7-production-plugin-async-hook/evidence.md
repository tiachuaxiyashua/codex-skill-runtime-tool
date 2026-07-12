# P1.7 Production Plugin and Async Hook Evidence

## Scope

- Targets: `P1-02`, `P1-03`, `P1-08`, `P1-11`, `P1-12`
- Capabilities: `FMT-10`, `HOK-05`, `STA-04`, `PRD-02`, `PRD-07`
- Branch: `feat/universal-runtime-p1`
- Commit: WORKTREE while active

Evidence is appended only after the corresponding command exits zero.

## Environment

- Python 3.9.6
- Codex CLI 0.142.4
- OpenSpec 1.4.1
- Runtime schema 8

## TDD / PDCA

### Cycle 1: Exact phase exit

- RED: a catalog with `MISSING=0` and a required `PARTIAL` capability was incorrectly eligible for an
  inventory-only close decision.
- GREEN: `phase_exit_report` and `capability_catalog.py phase-exit --phase P1` now fail with exact capability
  IDs unless every required item is `SUPPORTED` or `VERIFIED`.

### Cycle 2: Plugin package materialization

- RED: lifecycle rows could be installed without verified package contents, active package projection, or a
  recoverable filesystem pointer.
- GREEN: directory and zip packages are manifest-validated, traversal/link/special-file safe, content-addressed,
  atomically projected, restart-reconciled, upgradeable, rollbackable and uninstallable.
- A concurrency RED showed two identical simultaneous installs produced one success and one `already installed`
  error. Identical current version/digest installs are now idempotent, while conflicting content still fails.

### Cycle 3: Durable asynchronous Hook execution

- RED: `async: true` was metadata only and `HookDispatcher.fire` still executed command handlers inline.
- GREEN: the caller persists an executable v8 request, launches a detached worker, uses a lease/fencing token,
  and records one terminal result correlated to the original event and session.
- Cancellation commits `CANCELLED` before terminating the worker process group; stale completion cannot replace
  the terminal result. Timeout kills the full handler process group. Duplicate claims fail, expired leases are
  requeued, and a detached worker completes after its launcher parent exits.

## Focused verification

All commands below exited 0.

| Command | Exit | Result |
|---|---:|---|
| `openspec validate p1-7-production-plugin-async-hook --strict` | 0 | Change valid under OpenSpec 1.4.1. |
| `python3 -m unittest tests.integration.test_async_hook_dispatcher tests.integration.test_plugin_package_materialization tests.integration.test_plugin_and_async_hook_services tests.e2e.test_plugin_cli_lifecycle tests.integration.test_phase_one_closure tests.integration.test_state_migration tests.unit.test_cli_version -v` | 0 | 39 focused schema, package, Hook, CLI, composition and migration tests passed. |

Full release, differential, soak, selftest, benchmark, package and portability evidence is intentionally not
recorded here until the final P1.7 gate is run on the completed worktree.

## Final closure

The final P1.8 release train supersedes the deferred statement above. On Python 3.9.6, Codex CLI 0.142.4,
Claude Code 2.1.177 and runtime schema 16, `python3 codex-skill-runtime-core/core_cli.py release-gate`
exited 0 with 283 tests. Differential, 20-session soak, legacy selftest, benchmark, compile, schema-current
wheel, clean install, doctor, Runtime MCP, N-1 rollback and independent-root gates also exited 0. Full command
and external-gate evidence is recorded in `openspec/changes/p1-8-phase-one-release-closure/evidence.md`.

## Rollback

Stop asynchronous workers, preserve the schema v8 database and immutable plugin store for export, restore the
pre-upgrade database backup, reinstall the previous wheel, and disable active-pointer reconciliation before an
older binary starts.
