## Context

P1.0-P1.2 provide IR, fail-closed outcomes, SQLite/WAL, format adapters, providers, hosts and continuous
sessions. Existing MCP support covers several transports but reconnects per method and only directly exposes
tools/resources. Existing workers/monitor-like jobs use JSON compatibility files and are not one recoverable
orchestration model.

Frozen MCP profiles are 2025-03-26 and 2025-11-25. Runtime extensions are namespaced and never advertised
as standard protocol behavior.

## Decisions

### Stateful MCP

`McpSession` owns one negotiated transport, request IDs, server capabilities/instructions, notifications,
progress, cancellation and server-initiated request handlers. Standard methods cover tools, resources,
prompts, roots, completion, logging, sampling, elicitation and tasks. Unknown metadata round-trips.
Reconnect uses bounded exponential backoff and refreshes capabilities; non-idempotent calls are not replayed.

### ToolProvider

Every provider exposes descriptor, health, list and execute with stable input/output schema, event stream,
timeout/cancel, Outcome and artifacts. Runtime tools adapt the existing executor. Browser is stateful HTTP
navigation. Computer is a deterministic virtual reference desktop supporting observe/click/type/window and
portable screenshot artifacts; real OS backends remain capability-negotiated plugins.

### Orchestration

Workflow execution uses an acyclic graph, deterministic ready-node ordering, bounded parallelism, input hash
cache, node outcomes and restart resume. Team state includes lead/member/ownership/messages/handoff/ack.
Goal state validates completion conditions and budget/deadline/blocker/stop policy against evidence.

### Background events

Monitor stdout lines become ordered persisted events. Channel ingest uses identity/pairing, event ID dedup,
offset, ack and replay. Automation stores one-shot/interval/cron-like schedule metadata, timezone, missed-run
and concurrency policy; deterministic due-trigger evaluation is separate from wall-clock sleeping.

## Error Handling

Cycles, missing dependencies, duplicate tool results, unknown MCP responses, stale team ownership, fake goal
completion, monitor process loss, duplicate/out-of-order channel events and overlapping forbidden automation
runs fail explicitly. Cancellation is idempotent and terminal. Recovery never repeats a committed terminal
node/event.

## Migration And Rollback

Schema v3 is additive and transactional. Compatibility files continue as projections. Rollback disables v3
services and leaves their rows/export intact; no source declarations or artifacts are removed.

## Test Strategy

- MCP conformance peer with server requests, notifications, progress/cancel/tasks and reconnect faults.
- ToolProvider contract with runtime/browser/virtual-computer artifacts.
- Workflow success/failure/parallel/cache/restart/cycle tests.
- Team messaging/ownership/handoff/dedup, Goal evidence/budget/deadline tests.
- Real monitor process, channel duplicate/offset/replay and deterministic automation trigger E2E.
- Full prior-phase, package, legacy and 20-session regressions.
