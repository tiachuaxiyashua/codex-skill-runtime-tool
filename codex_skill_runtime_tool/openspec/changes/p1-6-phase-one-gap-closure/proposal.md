## Why

The phase-one closure audit identifies fourteen `MISSING` capabilities. Code inspection shows that ten have
production implementations but remain `MISSING` because their full live acceptance is unavailable, while
plugin lifecycle, durable asynchronous hooks, and MCP Apps UI bridging still lack runtime services. A single
`MISSING` state currently conflates implementation absence with an unverified release environment.

This change closes locally executable gaps for targets `P1-02`, `P1-03`, `P1-05`, `P1-06`, `P1-11`,
`P1-12`, and `P1-13`, covering `FMT-09`, `FMT-10`, `FMT-14`, `FMT-15`, `FMT-16`, `FMT-18`, `HOK-05`,
`MCP-18`, `PRV-03`, `HST-05`, `HST-06`, `HST-07`, `HST-10`, and `PRD-04`.

## What Changes

- Add a deterministic phase closure report generated from the canonical capability catalog.
- Add transactional plugin install, enable, disable, upgrade, rollback, uninstall, dependency, and
  authorization state.
- Add durable asynchronous hook dispatch with leases, cancellation, restart recovery, event correlation,
  and one terminal result.
- Add MCP Apps resource and tool-view binding support with message/artifact bridging and headless fallback.
- Reconcile existing phase-one implementations from `MISSING` to `PARTIAL` only when exact production code,
  named tests, and this evidence are present.
- Preserve official provider, real Codex/Claude user-thread, host UI, and Linux/Windows gates as unverified.

## Impact

New vendor-neutral services and schema migration, focused tests, catalog/report tooling, generated views,
operations documentation, and release evidence. No vendor branch enters the execution or state kernels.
