# mcp-tools-orchestration Specification

## Purpose
TBD - created by archiving change p1-3-mcp-tools-orchestration-background. Update Purpose after archive.
## Requirements
### Requirement: MCP sessions negotiate and remain stateful

The runtime SHALL negotiate protocol version and capabilities once per healthy MCP session, SHALL support
standard client and server request families, and SHALL preserve server instructions and unknown metadata.

#### Scenario: Server requests sampling during a tool call
- **WHEN** a negotiated server sends `sampling/createMessage`
- **THEN** the configured provider handler returns a correlated result and the original tool call continues

### Requirement: MCP progress cancellation and tasks are durable

Progress, cancellation and task lifecycle SHALL map to ordered runtime events/jobs with one terminal result.

#### Scenario: Long MCP task is cancelled
- **WHEN** runtime cancellation races with task completion
- **THEN** exactly one terminal state is committed and later duplicate notifications do not change it

### Requirement: Tool providers share one execution contract

Runtime, MCP, Browser and Computer providers SHALL expose stable schema, health, timeout/cancel, Outcome,
events and artifact references, and unsupported operations SHALL fail before side effects.

#### Scenario: Computer reference task completes
- **WHEN** a workflow observes a virtual desktop, focuses a window, clicks a field, types text and captures
  a screenshot
- **THEN** ordered actions and the screenshot artifact are persisted and replayable

### Requirement: Workflows execute recoverable DAGs

Workflow nodes SHALL respect dependencies, branches, bounded parallelism, cache keys, failure propagation,
node outcomes and restart resume without repeating committed terminal nodes.

#### Scenario: Worker restarts after one node commits
- **WHEN** a workflow service restarts before the next ready node
- **THEN** the committed node is not rerun and remaining nodes continue from persisted state

### Requirement: Teams and goals are executable state

Teams SHALL provide membership, ownership, messaging, handoff, ack and lifecycle. Goals SHALL enforce
evidence-backed completion conditions, budget, deadline, blockers and stop policy across turns.

#### Scenario: Goal claims completion without evidence
- **WHEN** completion is requested while a required condition has no verified evidence
- **THEN** completion is rejected and the goal remains active with the missing condition identified

### Requirement: Monitors channels and automations recover

Monitor output, channel identity/cursor/dedup/ack/replay and automation triggers SHALL be transactional and
recover after service restart without lost or duplicate terminal effects.

#### Scenario: Channel event is delivered twice
- **WHEN** the same channel identity and event ID are ingested again
- **THEN** the original persisted event/offset is returned and routing executes only once
