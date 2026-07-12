## ADDED Requirements

### Requirement: Direct and nested Agents use the unified execution path

Direct and nested Agent invocation SHALL use the runtime structured action loop and ToolProvider contract.
Required child failures SHALL propagate to the parent outcome. Nested delegation SHALL have a fixed maximum
depth and SHALL preserve distinct parent and child transcript evidence.

#### Scenario: An Agent delegates a file read
- **WHEN** a direct Agent delegates to a child Agent and the child needs `read_file`
- **THEN** both Agents use structured turns, the tool event is persisted, and the parent returns its own final

#### Scenario: Agents delegate recursively
- **WHEN** nested delegation reaches the configured maximum depth
- **THEN** no deeper Agent is created and the failure propagates to a nonzero public outcome

### Requirement: Catalog maturity is evidence-derived

Every phase-one maturity increase SHALL name production-path code, an automated test, and OpenSpec evidence.
Unavailable live-host, live-provider, or platform evidence SHALL remain explicitly open.

#### Scenario: Local tests pass but a platform gate is absent
- **WHEN** macOS suites pass and no Linux or Windows job has run for the candidate
- **THEN** local capabilities may advance only to their proven maturity and cross-platform readiness remains open

### Requirement: Observable state replay is deterministic and fail-closed

The runtime SHALL reconstruct canonical session, event and artifact state without repeating external side
effects. Replay SHALL produce the source state hash or fail. A failed replay SHALL remove its partial target
and restore blob reference counts.

#### Scenario: A referenced blob is missing during replay
- **WHEN** replay validates an artifact whose content-addressed blob is absent
- **THEN** replay fails, the target session does not remain, and source references are unchanged

### Requirement: Provider fallback preserves required capabilities

Provider selection SHALL filter unavailable or capability-incomplete candidates before applying preference,
cost or latency ordering. Optional capability loss SHALL remain an explicit degradation.

#### Scenario: The preferred provider lacks a required capability
- **WHEN** the preferred provider lacks vision and another candidate retains vision and tools
- **THEN** the capable provider is selected before transport and the required capability is not dropped

### Requirement: Session migration and external push are explicit

Provider/component session migration SHALL preflight required capabilities and preserve a rollback checkpoint.
Archive, restore and soft-delete SHALL preserve session metadata and artifacts. A paired Channel push SHALL
route once to its active session using the external event identity as an idempotency boundary.

#### Scenario: A duplicate Channel event targets an active session
- **WHEN** the same paired external event is ingested twice
- **THEN** one ordered session event is persisted with the original payload
