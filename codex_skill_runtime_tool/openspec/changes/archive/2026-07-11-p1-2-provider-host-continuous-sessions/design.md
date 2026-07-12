## Context

P1.0 provides vendor-neutral IR, structured outcomes, and SQLite/WAL. P1.1 provides Claude/Codex format
compilers. Provider and host ports are currently too small: `complete(request)` and `execute(component,
context)` cannot express streaming, usage, cancellation, native session identity, or lifecycle operations.

Frozen upstreams are Codex app-server 0.142.4, Claude Code 2.1.177, OpenAI Responses v1 wire behavior,
and Anthropic Messages 2023-06-01 wire behavior. Online docs MCP is configured but unavailable in this
thread; local generated schemas and record/replay HTTP fixtures are the reproducible contract source.

## Decisions

### Provider contract

`ProviderRequest` carries model, conversation reference, ordered content, tools, structured-output schema,
modalities, reasoning/effort, cache hints, metadata and idempotency key. `ProviderEvent` normalizes text,
reasoning summary, tool call delta/completion, usage, error and terminal events while retaining namespaced
raw vendor data. `ProviderResult` contains stable outcome, conversation/response IDs, content, tool calls,
usage and ordered events.

Adapters expose capabilities before execution. Missing required capabilities fail before transport; optional
capabilities produce explicit degradation. Transport injection is the record/replay boundary. Credentials are
references/config and never stored in fixtures.

### Host contract

Hosts expose capability snapshots and start/resume/fork/turn/steer/interrupt operations. Codex uses one
persistent app-server JSON-RPC connection. Claude uses `--input-format=stream-json --output-format=stream-json`
with `--session-id`, `--resume`, and `--fork-session`. Standalone delegates turns directly to a provider.
Unsupported host lifecycle methods fail explicitly rather than silently creating a new conversation.

### Persistent continuity

ConversationService stores runtime session/thread/turn/item/event rows plus a versioned session snapshot:
provider, host, native IDs, component hash, tools, model, mode, approval policy and pending work. Resume
loads the same snapshot unless an explicit migration is requested. Fork copies immutable history references
and creates isolated subsequent state. Steer is ordered against an active turn; interrupt/cancel closes once.

### Performance contract

The ten-turn corpus sends only the new turn plus provider/host conversation reference after turn one.
Repeated input bytes are compared with the legacy full-history baseline and must improve by at least 50%.
No provider network latency SLO is claimed from record/replay; live smoke timing remains separate evidence.

## Error Handling

Provider errors normalize auth, rate limit, transient server, timeout, context, invalid request, tool,
cancelled and unknown categories. Retry honors idempotency and Retry-After. Unknown exceptions close as
failed. Host disconnection preserves cursor/native IDs and allows bounded reconnect. Snapshot mismatch,
unknown native ID, stale steer, double terminal, and fork contamination are explicit failures.

## Migration And Rollback

Schema migration is additive and transactional. Rollback disables new adapters/services and keeps P1.1
format compiler plus legacy CLI facade. New rows can be exported; no legacy session files are deleted.

## Test Strategy

- Provider contract kit against fake, OpenAI replay, and Anthropic replay transports.
- Chunk-boundary randomization, tool correlation, structured output, multimodal, usage, retry/cancel faults.
- Codex app-server live lifecycle differential without model turns where possible.
- Claude command/stream/session command golden and optional authenticated smoke.
- Ten-turn standalone continuity, restart/resume, fork isolation, steer ordering and cancel terminal tests.
- Full P1.0/P1.1, legacy 57, package and 20-session regressions.
