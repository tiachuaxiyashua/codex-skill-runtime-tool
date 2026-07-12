## Why

P1.0 through P1.4 produced executable runtime capabilities, but the canonical catalog and phase checklist
still contain pre-implementation maturity values. Conversely, several phase-one acceptances require live
providers, real user-thread host invocation, or non-macOS runners that are unavailable locally. Phase one
cannot be closed honestly until proven implementation is distinguished from stale bookkeeping and external
release gates.

This change closes targets `P1-01`, `P1-05`, `P1-06`, `P1-07`, `P1-11`, `P1-12`, and `P1-14` only where
current evidence permits. It audits capabilities `KRN-05`, `PRV-01`, `HST-01`, `SES-02`, `SES-07`,
`ORC-01`, `ORC-05`, `ORC-08`, `MCP-06` through `MCP-10`, `MCP-15`, `COR-08`, and `PRD-04`.

## What Changes

- Make direct and nested Agent execution use the same structured ToolProvider action loop as Skills and
  Runtime MCP, with bounded recursion, fail-closed propagation, and isolated transcript evidence.
- Reconcile catalog maturity only when a named test and OpenSpec evidence both exist.
- Add deterministic state replay and provider-routing contracts for locally closable core gaps.
- Rebuild and reinstall the release artifact, then rerun every phase-one hermetic, differential, soak,
  compatibility, governance, and package gate.
- Keep platform, official live-provider, and real Codex App/Claude user-thread gates explicitly unverified.

## Impact

- `runtime/runtime.py`, `runtime/action_loop.py`, state/provider services, focused tests, capability catalog,
  generated views, implementation checklist, release evidence, and wheel hash.
- No schema-destructive migration. Rollback reinstalls the prior `1.0.0` wheel and restores the catalog and
  generated documents from the previous revision.
