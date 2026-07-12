# P1.0-C ExecutionOutcome Fail-Closed Evidence

## Scope

- Target: `P1-07`
- Capabilities: `COR-01`, `COR-02`, `COR-03`, `COR-04`, `COR-06`, `COR-07`
- Versions: Runtime IR `runtime-ir/v1`, Python 3.9.6, OpenSpec 1.4.1
- Branch: `feat/universal-runtime-p1`
- Commit: WORKTREE while active

## Plan Baseline

`P1.0-B` archived with 29 unit tests and OpenSpec strict 2/2. Legacy selftest remained 57/57 with three
documented environment skips. `openspec validate --all --strict` exited 0 before this change. Code
inspection confirms model `final` bypasses previous tool failures and runtime maps `FINAL` to `PASS`.

## TDD / PDCA Log

### Cycle 1: Original fail-open probe

- Plan: run the real `StrictActionLoop` with fake Codex/tool boundaries.
- Do: `python3 -m unittest discover -s codex-skill-runtime-core/tests/characterization -p
  'test_claimed_success_after_tool_error.py' -v` failed as expected: wanted `FAILED`, got `FINAL`, while
  the recorded tool status was `ERROR` and final text was `CLAIMED_SUCCESS`.
- Act: introduced structured outcome reduction before accepting a model final claim.

### Cycle 2: State machine and surfaces

- Plan: test legal terminal transitions, required/optional/recovered statuses, cancellation/unknown status,
  gate, exit code, node state, and JSON before implementation.
- Do: tests failed because `runtime.outcomes` and `gate_from_outcome` did not exist.
- Act: implemented immutable outcomes, reducer, surface projections, and outcome-aware gate records. Seven
  unit tests pass.

### Cycle 3: Strict-path integration and compatibility

- Check: the first full legacy selftest returned `total=57 failed=3`: conversational loop, plain-text final,
  and schema fallback expected legacy success status `FINAL` but received structured `SUCCESS`.
- Root cause: `ActionLoopResult.status` is a documented transitional display field; callers had been moved
  to `outcome`, but the display projection was changed unnecessarily.
- Act: restored only the compatibility projection `SUCCESS -> FINAL`; failed outcomes remain
  `FAILED/BLOCKED/CANCELLED/DEGRADED`. A dedicated test locks both sides. The next full selftest returned
  `total=57 failed=0`.

### Cycle 4: Unknown executor exceptions

- Check: a new characterization test showed an executor `RuntimeError` escaped the action loop.
- Root cause: serial and parallel action execution shared no exception-closing boundary.
- Act: the batch execution boundary now returns `FAILED` with `cause_type` and `cause_message`; both
  characterization tests pass.

## Final Verification

| Command | Exit | Result |
|---|---:|---|
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -v` | 0 | 36 unit tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/characterization -v` | 0 | 2 fail-open/exception tests passed. |
| `python3 -m compileall -q codex-skill-runtime-core/runtime codex-skill-runtime-core/tests scripts` | 0 | Runtime, tests, and scripts compile. |
| `python3 scripts/capability_catalog.py validate` | 0 | 158 capabilities valid. |
| `python3 scripts/generate_capability_docs.py --check` | 0 | Generated views current. |
| `python3 scripts/validate_change_evidence.py p1-0-c-execution-outcome-fail-closed` | 0 | Evidence valid. |
| `openspec validate p1-0-c-execution-outcome-fail-closed --strict` | 0 | Change valid. |
| `python3 -B codex_skill_runtime_tool/codex-skill-runtime-core/core_cli.py --runtime-env codex_skill_runtime_tool/config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`; 3 existing environment skips. |

## Maturity Decision

- `COR-01`, `COR-02`, and `COR-03` advance to `SUPPORTED` with exhaustive transition/reducer,
  characterization, and strict-path evidence.
- `COR-04` remains `PARTIAL`: timeout/cancel/compensation still needs provider/tool/hook/agent/workflow
  fault injection.
- `COR-06` remains `PARTIAL`: executor exception closure is proven, but all-layer random exceptions and
  process-kill recovery are not.
- `COR-07` remains `PARTIAL`: strict paths use one outcome, but CLI/API/UI three-surface snapshot golden
  waits for the API/UI/state work packages.

## Unresolved Gaps

- `COR-05` idempotency/retry and `COR-08` deterministic replay are outside this change.
- Non-strict legacy provider paths still use process return codes until provider/host adapters migrate.
- Three environment-dependent legacy tests remain skipped and are not compatibility evidence.

## Rollback

Remove `runtime/outcomes`, restore legacy action-loop/gate projections, and remove additive outcome JSON.
No session database or user repository migration is involved.
