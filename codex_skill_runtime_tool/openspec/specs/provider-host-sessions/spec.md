# provider-host-sessions Specification

## Purpose
TBD - created by archiving change p1-2-provider-host-continuous-sessions. Update Purpose after archive.
## Requirements
### Requirement: Provider behavior is vendor-neutral and capability-negotiated

The runtime SHALL expose one provider request/event/result/error contract and SHALL reject missing required
capabilities before transport execution.

#### Scenario: Required capability is unavailable
- **WHEN** a request requires a capability absent from the selected model/provider snapshot
- **THEN** execution fails before a network call and identifies the missing capability

### Requirement: OpenAI and Anthropic use native provider APIs

The OpenAI adapter SHALL use Responses semantics and the Anthropic adapter SHALL use Messages semantics,
including native conversation/cache identifiers, streaming, tools, structured output, usage and cancellation.

#### Scenario: Stream chunk boundaries change
- **WHEN** the same recorded response is split into different byte or event chunks
- **THEN** normalized content, tool calls, usage, terminal result and event order remain equivalent

### Requirement: Host lifecycle is explicit

Codex, Claude, and standalone hosts SHALL expose start, resume, fork, turn, steer, interrupt/cancel and
capability discovery, and SHALL reject unsupported lifecycle operations without starting a replacement session.

#### Scenario: Host cannot steer an active turn
- **WHEN** steer is requested from a host without steer capability
- **THEN** the request fails explicitly and the active turn identity remains unchanged

### Requirement: Session snapshots preserve semantics

Resume SHALL preserve provider, host, model, component/tool/policy/mode snapshots, native IDs, pending work,
and event cursor unless an explicit validated migration is requested.

#### Scenario: Process restarts before resume
- **WHEN** a ten-turn conversation is reopened from a fresh service instance
- **THEN** the next turn uses the same snapshot and native conversation reference without full-history resend

### Requirement: Fork and cancellation are isolated and terminal

Fork SHALL share immutable prior history but isolate subsequent turns and artifacts. Interrupt/cancel SHALL
propagate once and produce one consistent terminal outcome.

#### Scenario: Parent and child continue in parallel
- **WHEN** a conversation forks after a selected turn and both branches receive new turns
- **THEN** neither branch sees the other's new content, state, terminal outcome or artifacts

### Requirement: Continuity reduces repeated context

After the first turn, provider/host requests SHALL use native conversation state or incremental context and
SHALL reduce repeated input bytes by at least 50 percent against the frozen full-history baseline without
reducing semantic corpus success.

#### Scenario: Ten-turn corpus completes
- **WHEN** the same ten-turn corpus runs through a continuity-capable host/provider
- **THEN** all turn assertions pass and repeated input accounting meets the threshold
