# format-adapters Specification

## Purpose
TBD - created by archiving change p1-1-claude-codex-format-adapters. Update Purpose after archive.
## Requirements
### Requirement: Claude declarations compile losslessly

The runtime SHALL compile the frozen Claude Code 2.1.177 Skill, Command, Agent, Plugin, Hook, MCP,
instruction/config, workflow, monitor, and channel declaration surfaces into Runtime IR with provenance.

#### Scenario: Claude field is unknown
- **WHEN** a valid declaration contains an adapter-unknown field
- **THEN** the value remains in Claude vendor extensions and receives an `UNSUPPORTED` field report

### Requirement: Codex declarations compile losslessly

The runtime SHALL compile Codex 0.142.4 Skill/interface, AGENTS/config/requirements, Plugin, Hook, MCP,
apps/connectors, and stable app-server declaration surfaces while keeping experimental fields distinct.

#### Scenario: Experimental field is encountered
- **WHEN** a field exists only in the experimental schema
- **THEN** its provenance and stability are experimental and it does not satisfy a stable requirement

### Requirement: Every observed field has support status

Each known or encountered declaration field SHALL have exactly one `SUPPORTED`, `DEGRADED`, or
`UNSUPPORTED` report with source, version, and reason.

#### Scenario: Coverage is incomplete
- **WHEN** compilation encounters a field without a report
- **THEN** conformance validation fails before execution planning

### Requirement: Mixed declarations are composable

The runtime SHALL union complementary Claude, Codex, and runtime-native declarations with deterministic
identity and SHALL report incompatible scalars instead of classifying the component as one vendor.

#### Scenario: Hybrid skill has both interfaces
- **WHEN** one identity has Claude execution metadata and Codex interface metadata
- **THEN** both are preserved in one component and its plan may combine native and runtime execution

### Requirement: Format behavior is differentially verified

The runtime SHALL compare normalized fixture/discovery results against the frozen local Claude Code and
Codex binaries and SHALL treat required unavailable probes as failures rather than silent skips.

#### Scenario: Upstream observed schema changes
- **WHEN** a generated schema or normalized discovery differs from the frozen fixture
- **THEN** differential tests fail and identify stable/experimental profile and changed fields
