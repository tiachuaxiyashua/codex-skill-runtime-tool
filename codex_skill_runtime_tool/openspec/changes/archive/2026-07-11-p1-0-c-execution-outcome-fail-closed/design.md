## Context

Legacy tool status values are `OK`, `ERROR`, and `BLOCKED`; cancellation/timeout can surface through tool
data or process results. Model protocol status values are `action_required`, `final`, and `blocked`. These
must reduce into one independent execution state rather than being interpreted separately by each caller.

## Goals / Non-Goals

**Goals:** deterministic fail-closed reduction, explicit recovery, cancellation propagation, unknown-error
closure, and one CLI/API/UI-compatible outcome projection.

**Non-Goals:** retry/idempotency policy (`COR-05`), deterministic event replay (`COR-08`), durable database,
or rewriting every non-strict legacy path.

## Decisions

### State machine

`RUNNING` may transition exactly once to `SUCCESS`, `FAILED`, `BLOCKED`, `CANCELLED`, or `DEGRADED`.
Terminal outcomes are immutable. Unknown transition names and terminal-to-terminal changes are rejected.
`DRY_RUN` is execution mode metadata, not a success terminal state.

### Tool reduction

Each tool observation records step ID, tool, raw status, required flag, recovery key, summary, and evidence.
`OK` passes. Required `ERROR` becomes `FAILED`; required `BLOCKED` becomes `BLOCKED`; required
`CANCELLED` becomes `CANCELLED`; unknown required status becomes `FAILED`. Optional failures contribute
`DEGRADED` evidence. A failed required observation may be recovered only by a later `OK` observation with
the same non-empty recovery key and `recovers: true`.

### Model final is a claim, not a verdict

On model `final`, the reducer first evaluates all tool observations. It returns `SUCCESS` only when no
unrecovered required failure exists, `DEGRADED` for optional failures, or the fail-closed terminal status.
The model final text remains the outcome message but cannot override status.

### Transitional surface compatibility

`ActionLoopResult` owns `outcome`; `status` and `final` remain read-only compatibility projections.
`GateResult` carries the same outcome and projects legacy `PASS/FAIL/BLOCKED/WARN/DRY-RUN` for display.
Strict runtime paths use shared helpers for node state, exit code, QA eligibility, serialization, and gates.

## Error Handling

Unexpected exceptions become `FAILED` with cause type/message. Empty/invalid model responses remain
`BLOCKED`. Timeout maps to `FAILED` with timeout metadata unless an explicit cancellation signal maps to
`CANCELLED`. Serialization never drops failed steps or evidence.

## Migration And Rollback

Existing JSON keeps `status`, `final`, and `tool_results` and adds `outcome`. Existing callers can read the
old fields during phase one. Rollback removes new outcome fields/modules and restores legacy mapping; no
persisted schema migration is required.

## Test Strategy

- Characterization: fake model emits failed action then claimed final; result must not pass.
- Unit transition table: every legal/illegal transition and terminal immutability.
- Reducer table: required, optional, recovered, timeout, cancellation, and unknown statuses.
- Gate/surface contract: one outcome maps consistently to display status, exit code, node state, and JSON.
- Full legacy selftest after integration.
