## Why

The strict action loop records tool failures but accepts a later model `final` response as success. Runtime
callers then map `FINAL` to `PASS`, so automation can report completion after required work failed.

This change implements target `P1-07` and capabilities `COR-01`, `COR-02`, `COR-03`, `COR-04`, `COR-06`,
and `COR-07`.

## What Changes

- Add the structured `ExecutionOutcome` model and legal transition/reduction rules.
- Make required tool `ERROR`, `BLOCKED`, `CANCELLED`, and unknown statuses fail closed.
- Allow failure continuation only for explicit optional steps or evidence-backed recovery.
- Preserve cancellation, timeout, cause, failed-step, and evidence details.
- Make strict action-loop results and gates consume one outcome while retaining transitional display fields.
- Add characterization and state-machine tests, including the original claimed-success probe.

## Capabilities

### New Capabilities

- `execution-outcome`: Defines terminal states, transition invariants, tool reduction, recovery, and surface
  projection.

### Modified Capabilities

- `runtime-ir`: Reuses the existing outcome declaration slot; behavioral reduction lives in this change.

## Impact

- New modules under `runtime/outcomes/` and tests under characterization/unit.
- `runtime/action_loop.py`, `runtime/gates.py`, and strict paths in `runtime/runtime.py` consume outcomes.
- No provider, host, session database, or public command syntax change.
