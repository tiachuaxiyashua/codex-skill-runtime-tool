## Why

The legacy runtime parses Claude- and Codex-shaped data directly into execution modules. This prevents
mixed declarations from being merged deterministically and would require every future provider or host to
add vendor branches throughout the kernel.

This change implements target `P1-01` and capabilities `KRN-01`, `KRN-02`, `KRN-03`, `KRN-04`, and
`KRN-08`. It is the dependency boundary for later Claude/Codex format, provider, host, and tool changes.

## What Changes

- Add the versioned `runtime-ir/v1` vendor-neutral data model and canonical JSON round-trip.
- Preserve unknown vendor extensions and field-level source provenance.
- Add deterministic component identity, merge, conflict diagnostics, and canonical hashing.
- Define Format, Model Provider, Host, and Tool Provider protocols without vendor imports.
- Add a typed adapter registry that rejects duplicate names and category mismatches.
- Add architecture tests that prevent provider-specific imports from entering the new kernel packages.

## Capabilities

### New Capabilities

- `runtime-ir`: Defines vendor-neutral types, serialization, identity, merge, diagnostics, adapter ports,
  and extension registration.

### Modified Capabilities

- `capability-governance`: Runtime IR evidence remains traceable to catalog IDs and frozen versions.

## Impact

- New modules under `runtime/ir/`, `runtime/adapters/`, and `runtime/catalog/`.
- New unit tests only; no legacy CLI, runtime execution, state, provider call, or user Skill changes.
- Python 3.9 remains the minimum interpreter for this change.
