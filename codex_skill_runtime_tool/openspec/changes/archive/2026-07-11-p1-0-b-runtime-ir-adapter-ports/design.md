## Context

Target `P1-01` requires mixed Claude, Codex, and runtime-native declarations to compile into one component
graph. Phase one later adds `ExecutionOutcome` and durable state, but this change must define stable type
slots for them now without duplicating their later state machines.

## Goals / Non-Goals

**Goals:**

- Lossless, deterministic `runtime-ir/v1` serialization on Python 3.9+.
- Explicit source, scope, version, priority, enabled state, and vendor extensions.
- Stable identity and diagnostics independent of discovery order.
- Dependency-inversion ports and an extensible category-aware registry.

**Non-Goals:**

- Parse Claude/Codex files, invoke models, execute tools, or persist sessions.
- Implement outcome reduction, workflow scheduling, provider negotiation, or host resume.
- Replace legacy public types in one rewrite.

## Decisions

### Frozen IR envelope

Every serializable IR object uses `schema_version: runtime-ir/v1`, `kind`, `identity`, `sources`,
`extensions`, and kind-specific fields. Unknown top-level data is rejected; unknown vendor data belongs in
`extensions` under a vendor namespace. JSON is canonicalized with sorted keys, compact separators, UTF-8,
and SHA-256.

### Stable type set

The first schema contains `ComponentSource`, `WorkflowSpec`, `WorkflowGraph`, `AgentSpec`, `TeamSpec`,
`GoalSpec`, `MonitorSpec`, `ChannelSpec`, `AutomationSpec`, `PluginSpec`, `HookSpec`, `ToolSpec`,
`ToolProviderSpec`, `ModelRequirement`, `ModelCapabilities`, `SessionSpec`, `ThreadSpec`, `TurnSpec`,
`ItemSpec`, `RuntimeEvent`, `ArtifactRecord`, `EvidenceRecord`, `ExecutionOutcomeSpec`, and
`CompatibilityReport`. These are declarations and records; later changes own behavioral state machines.

### Deterministic merge

Canonical identity is `<kind>:<normalized namespace>:<normalized name>`. Sources are deduplicated and
sorted by priority, format, file, and scope. Mapping fields merge recursively. Set-like scalar lists use a
canonical union. Identical scalars coalesce; different non-null scalars produce a stable `CONFLICT`
diagnostic and no silent first-wins selection. Extensions preserve all namespaces and use the same rules.

### Ports and registry

Four runtime-checkable Protocols define `FormatAdapter`, `ModelProviderAdapter`, `HostAdapter`, and
`ToolProviderAdapter`. Ports exchange IR types or JSON-compatible records and expose name, version, and
capabilities. `AdapterRegistry` registers one name per category, rejects duplicates, and supports lookup,
listing, and capability inspection without importing vendor modules.

## Error Handling

- Invalid schema/kind/type data raises contextual `IRValidationError`.
- Conflicting declarations return `MergeResult` with sorted diagnostics; callers must inspect `ok`.
- Duplicate registry names and category mismatches raise deterministic `AdapterRegistrationError`.
- Hashing rejects non-JSON-compatible extension values instead of stringifying them.

## Migration And Rollback

This is an additive internal API. No session or user data is migrated. Legacy modules remain unchanged.
Rollback removes the new packages and tests; later changes must not depend on this change until it closes.

## Test Strategy

- Round-trip every stable type and preserve vendor extensions/provenance.
- Randomize source/declaration order and assert identical canonical JSON/hash.
- Assert scalar conflicts produce stable diagnostics and never first-wins data.
- Register fake adapters for every port and reject duplicate/mismatched adapters.
- Parse the new kernel imports with `ast` and reject vendor-specific module roots.
