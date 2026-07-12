# runtime-ir Specification

## Purpose
TBD - created by archiving change p1-0-b-runtime-ir-adapter-ports. Update Purpose after archive.
## Requirements
### Requirement: Versioned lossless Runtime IR

The runtime SHALL provide `runtime-ir/v1` representations for every stable type listed in target ledger
section 3.2 and SHALL round-trip all declared fields, sources, and vendor extensions without loss.

#### Scenario: Unknown vendor extension round-trips

- **WHEN** an IR object contains JSON-compatible data in a namespaced extension
- **THEN** serialization and deserialization preserve that data exactly
- **AND** canonical serialization produces the same SHA-256 hash after round-trip

#### Scenario: Unknown top-level field is supplied

- **WHEN** deserialization receives an undeclared top-level field
- **THEN** validation fails and identifies the field

### Requirement: Provenance is explicit

Every component declaration SHALL retain its source format, source file, scope, source version, priority,
and enabled state.

#### Scenario: Multiple declarations contribute fields

- **WHEN** declarations from different formats merge into one identity
- **THEN** the merged object retains all unique sources in deterministic priority order

### Requirement: Merge is deterministic and conflict-explicit

Merge results and canonical hashes SHALL be independent of discovery order. Incompatible scalar values
SHALL create stable diagnostics and SHALL NOT silently select the first declaration.

#### Scenario: Declaration order is randomized

- **WHEN** the same declarations are merged in any permutation
- **THEN** canonical JSON, hash, and diagnostics are identical

#### Scenario: Scalars conflict

- **WHEN** two declarations assign different non-null values to the same scalar field
- **THEN** the merge result is not `ok`
- **AND** the diagnostic identifies identity, field path, values, and sources

### Requirement: Vendor-neutral adapter ports

The kernel SHALL define Format, Model Provider, Host, and Tool Provider ports without importing vendor
implementations.

#### Scenario: Fake adapters are registered

- **WHEN** conforming fake adapters are registered in each category
- **THEN** they can be listed and resolved by category and stable name
- **AND** their declared versions and capabilities remain observable

#### Scenario: Adapter name is duplicated

- **WHEN** a second adapter uses an existing name in the same category
- **THEN** registration fails without replacing the first adapter

### Requirement: Kernel dependency direction is enforced

New `ir`, `catalog`, and adapter-port modules SHALL depend only on the Python standard library and
vendor-neutral runtime modules.

#### Scenario: Vendor-specific import enters the kernel

- **WHEN** architecture tests parse an import rooted at Claude, Codex, OpenAI, or Anthropic implementation
  packages in a kernel module
- **THEN** the test fails and identifies the file and import
