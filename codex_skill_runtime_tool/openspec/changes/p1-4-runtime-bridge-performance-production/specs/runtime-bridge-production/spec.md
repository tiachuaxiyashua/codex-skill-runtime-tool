## ADDED Requirements

### Requirement: Hosts delegate through a standard Runtime MCP contract

The runtime SHALL expose discovery, compatibility, start, continue, answer, events, cancel and artifacts
through one standard MCP server and SHALL preserve host/thread correlation across background execution.

#### Scenario: Runtime asks a question and returns to the same host thread
- **WHEN** a host starts an incompatible Skill and the backend pauses for human input
- **THEN** the question, answer, subsequent progress and one terminal result retain the original correlation

### Requirement: Recursive routing fails before execution

Every delegated call SHALL carry bounded routing lineage and SHALL reject direct or indirect runtime loops
before invoking a provider, host or tool.

#### Scenario: Runtime delegates back to itself
- **WHEN** the runtime ID already exists in lineage or maximum depth is exceeded
- **THEN** start fails with a recursion diagnostic and no backend session is created

### Requirement: Context and result size are bounded before transport

Context assembly SHALL use model/window budgets and incremental state, and large results SHALL use verified
compression, pagination or blob references without discarding terminal/error/evidence semantics.

#### Scenario: Ten-turn conversation and large tool result
- **WHEN** the frozen corpus runs with native conversation state and a large structured result
- **THEN** repeated input falls by at least 50 percent and compression saves at least 30 percent with all
  semantic assertions unchanged

### Requirement: Overload and retention are deterministic

Queues and per-session quotas SHALL reject before resource exhaustion. Retention and GC SHALL support
dry-run and SHALL never remove active sessions or referenced artifacts.

#### Scenario: Slow consumer reaches its queue limit
- **WHEN** another event is offered to a full bounded queue
- **THEN** the event is not accepted, a retryable overload result is returned and persisted state is intact

### Requirement: Production diagnostics and release gates are explicit

Doctor SHALL report stable PASS/WARN/FAIL checks. Release discovery SHALL fail when a required suite has zero
tests and SHALL separate hermetic, live-provider, live-host, platform and soak evidence.

#### Scenario: A required suite is accidentally empty
- **WHEN** the release runner discovers zero tests for that suite
- **THEN** the release fails even if the underlying test command exits zero

### Requirement: Supported entrypoints share one production composition root

The supported CLI and Runtime MCP entrypoints SHALL construct the same format, provider, host, conversation,
tool, context and result services. Skill execution MAY retain the legacy compatibility facade, but model
turns SHALL flow through a registered HostAdapter and ConversationService rather than starting an unrelated
provider process for every strict step.

#### Scenario: A strict Skill needs multiple model turns
- **WHEN** the same runtime session executes two strict action-loop steps
- **THEN** both turns use one native host conversation, the ToolProvider policy is shared, and CLI/MCP expose
  the same conversation identity and cancellation behavior

### Requirement: Background execution survives the MCP server lifecycle

Background starts SHALL persist a replayable operation before returning, SHALL execute in a worker process
whose lifecycle is independent of the stdio MCP server, and SHALL use leases plus fencing so only the current
worker can append events or commit the one terminal result. Expired work SHALL be retried with the same bridge
session ID and an observable attempt number. This contract is at-least-once for arbitrary external Skill side
effects, not exactly-once.

#### Scenario: MCP server exits during a background Skill
- **WHEN** the stdio server exits after returning a RUNNING bridge session
- **THEN** the detached worker can complete without that server, a restarted server observes the same session,
  and concurrent or stale workers cannot create duplicate terminal results
