## ADDED Requirements

### Requirement: Plugin packages are verified and atomically materialized

The runtime SHALL validate directory and zip plugin inputs, reject unsafe archive members, derive a canonical
content digest, materialize immutable package contents, and atomically activate only a committed lifecycle
version.

#### Scenario: Zip package attempts path traversal
- **WHEN** an archive member is absolute, contains parent traversal, or represents a link or special file
- **THEN** installation fails before extraction outside the temporary package directory
- **AND** lifecycle state and active version remain unchanged

#### Scenario: Upgrade activation is interrupted
- **WHEN** package materialization completes but lifecycle commit or active-pointer replacement is interrupted
- **THEN** restart reconciliation restores the active pointer from committed lifecycle state
- **AND** no partial package is executed

### Requirement: Asynchronous Hook handlers use durable workers

The runtime SHALL persist every `async: true` handler request before returning, SHALL execute it through a
lease-fenced worker, SHALL correlate its terminal result to the original event/session, and SHALL recover
queued or expired work after restart.

#### Scenario: Async command handler is dispatched
- **WHEN** `HookDispatcher.fire` matches a command handler with `async: true`
- **THEN** the command is not executed on the caller stack
- **AND** a durable run ID is returned and later reaches one terminal result

#### Scenario: Cancellation races with worker completion
- **WHEN** cancellation commits before an async handler worker result
- **THEN** the run remains `CANCELLED`
- **AND** the stale worker cannot emit another terminal result

### Requirement: Phase closure uses exact exit evidence

The project SHALL provide a phase-exit report that fails while any required capability lacks release maturity
or any required external gate lacks current evidence. Aggregate absence of `MISSING` SHALL NOT satisfy exit.

#### Scenario: Phase has zero missing capabilities but partial entries
- **WHEN** phase one contains no `MISSING` entries but contains `PARTIAL`, `EMULATED`, or
  `NATIVE_PASS_THROUGH` required capabilities
- **THEN** phase-exit returns nonzero and lists the exact capability IDs and unmet acceptance
