# execution-outcome Specification

## Purpose
TBD - created by archiving change p1-0-c-execution-outcome-fail-closed. Update Purpose after archive.
## Requirements
### Requirement: Execution outcomes are structured and terminal

The runtime SHALL represent execution with `RUNNING`, `SUCCESS`, `FAILED`, `BLOCKED`, `CANCELLED`, or
`DEGRADED`, and terminal outcomes SHALL NOT transition again.

#### Scenario: Illegal terminal transition

- **WHEN** a caller attempts to change a terminal outcome to another status
- **THEN** the transition is rejected and the original outcome remains unchanged

### Requirement: Required failures fail closed

A required tool `ERROR`, `BLOCKED`, `CANCELLED`, timeout, exception, or unknown status SHALL prevent a
successful terminal outcome even when the model later claims completion.

#### Scenario: Model claims success after tool error

- **WHEN** a required tool returns `ERROR` and a later model response returns `final`
- **THEN** the action-loop outcome is `FAILED`
- **AND** gate status and process exit status do not report success

### Requirement: Optional and recovered failures are explicit

The runtime SHALL continue past a failure only when it is explicitly optional or has a later verified
recovery observation.

#### Scenario: Optional tool fails

- **WHEN** an action declares `optional: true` and returns `ERROR`
- **THEN** final status is `DEGRADED`, not `SUCCESS`
- **AND** the optional failure remains in outcome evidence

#### Scenario: Required failure is recovered

- **WHEN** a failed observation has a recovery key and a later `OK` observation explicitly recovers it
- **THEN** the final outcome may be `SUCCESS`
- **AND** both the failed and recovery observations remain recorded

### Requirement: Cancellation and unknown errors close execution

Cancellation SHALL propagate as `CANCELLED`; an unknown exception/status SHALL close as `FAILED` with
cause details and SHALL NOT leave execution running.

#### Scenario: Unknown tool status

- **WHEN** a required tool returns an unrecognized status
- **THEN** final outcome is `FAILED` and identifies the raw status

### Requirement: Surfaces consume one outcome

Strict CLI, API serialization, gate status, node state, and UI-compatible payloads SHALL derive from the
same `ExecutionOutcome`.

#### Scenario: Failed outcome is projected

- **WHEN** a strict action loop has a `FAILED` outcome
- **THEN** its gate is `FAIL`, exit code is nonzero, node state is failed, and serialized outcome is failed
