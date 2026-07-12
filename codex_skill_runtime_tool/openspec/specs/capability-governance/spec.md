# capability-governance Specification

## Purpose
TBD - created by archiving change p1-0-capability-governance. Update Purpose after archive.
## Requirements
### Requirement: Canonical capability catalog

The project SHALL maintain exactly one machine-readable catalog as the source of capability identity,
phase, maturity, version evidence, dependencies, tests, and release evidence.

#### Scenario: Catalog entry is complete

- **WHEN** catalog validation reads a capability entry
- **THEN** the entry contains every field required by the catalog schema
- **AND** all enum values, IDs, target references, and dependency references are valid

#### Scenario: Duplicate identity is rejected

- **WHEN** two entries use the same capability ID
- **THEN** validation fails with both source locations

### Requirement: Version and stability evidence

Every vendor or protocol capability SHALL reference a frozen version profile and SHALL declare one of
`STABLE`, `EXPERIMENTAL`, `OBSERVED`, or `RUNTIME_EXTENSION`.

#### Scenario: Experimental surface is not promoted

- **WHEN** a capability is supported only by an experimental upstream surface
- **THEN** it cannot be marked `VERIFIED` as a stable compatibility promise
- **AND** its compatibility report identifies the experimental dependency

### Requirement: Separate maturity and execution states

Catalog maturity SHALL use `MISSING`, `PARTIAL`, `EMULATED`, `NATIVE_PASS_THROUGH`, `SUPPORTED`,
`VERIFIED`, `DEPRECATED`, or `BLOCKED_BY_UPSTREAM`. Execution results SHALL use `SUCCESS`, `FAILED`,
`BLOCKED`, `CANCELLED`, or `DEGRADED` and SHALL NOT be stored as capability maturity.

#### Scenario: Execution result used as maturity

- **WHEN** a catalog entry supplies an execution-result value as its maturity
- **THEN** catalog validation fails

### Requirement: Deterministic generated views

The capability HTML data and target-ledger summary SHALL be generated or checked from the canonical
catalog and SHALL NOT contain independently edited capability status.

#### Scenario: Generated view drifts

- **WHEN** the checked-in generated view differs from current catalog output
- **THEN** the generation check exits nonzero and identifies the drifted artifact

### Requirement: OpenSpec traceability

Every implementation change after this governance change SHALL reference existing target IDs and
capability IDs, and its evidence SHALL identify tests and environment versions.

#### Scenario: Change omits capability IDs

- **WHEN** the change-evidence validator inspects an implementation change without a catalog ID
- **THEN** validation fails before the change can close

### Requirement: Lossless migration

The initial catalog migration SHALL preserve all 158 existing stable IDs and their displayed name,
domain, requirement class, phase, current maturity, implementation contract, and acceptance statement.

#### Scenario: Existing capability is lost

- **WHEN** migration validation compares the legacy HTML inventory with the catalog
- **THEN** any missing, duplicated, or changed ID causes validation to fail
