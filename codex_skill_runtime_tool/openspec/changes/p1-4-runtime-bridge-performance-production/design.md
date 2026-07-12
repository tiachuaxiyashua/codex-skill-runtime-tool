## Context

The P1.3 runtime is a capable standalone implementation but hosts cannot delegate an incompatible Skill to
it through a standard protocol. Existing event/session files are not a host delivery contract, context
helpers do not expose one deterministic budget API, and `unittest discover -s tests` can report zero tests
on Python 3.9 while exiting successfully.

Frozen upstreams are Codex 0.142.4, Claude Code 2.1.177, MCP 2025-11-25, Python 3.9+, SQLite schema v4,
and the P1.0-P1.3 capability catalog. The current machine provides macOS evidence. Linux/Windows are release
CI gates and SHALL remain explicitly unverified until their jobs produce evidence.

## Decisions

### Runtime MCP and lineage

`RuntimeMcpService` exposes eight tools: `runtime_discover`, `runtime_compatibility`, `runtime_start`,
`runtime_continue`, `runtime_answer`, `runtime_events`, `runtime_cancel`, and `runtime_artifacts`. A backend
port owns actual execution; the service owns persistence, correlation, paging and terminal consistency.
Every start/continue carries a routing lineage of runtime IDs. Duplicate IDs, direct/indirect cycles, or
depth above four fail before backend execution. Events include host/thread correlation and a monotonic
cursor. Question, progress, artifact, failure and result are ordinary persisted event types.

The stdio server implements MCP initialize, tools/list and tools/call. Codex and Claude bundles contain a
short Skill and MCP configuration which call this server. Host bundles do not duplicate runtime logic.

### Context and result policy

`ContextAssembler` accepts model window, reserved output, system/tool budgets and ordered items. It emits
only new turn/state delta after a native conversation reference is available; otherwise it retains newest
items and an authoritative summary reference before the request is sent. Ten-turn repeated input bytes
must improve by at least 50 percent against full-history replay.

`ResultCompressor` is pluggable and deterministic. The built-in structural compressor preserves errors,
terminal status, identifiers, paths, URLs, counts and head/tail evidence. It activates only when a frozen
semantic corpus remains 100 percent correct and byte/token proxy savings are at least 30 percent. Failure
falls back to the original result. External RTK-compatible commands are optional adapters, not required
dependencies.

### Limits, retention and operations

Bounded queues reject before enqueue, expose retryable overload outcomes, and enforce per-session event,
artifact-byte and active-operation quotas. Retention supports dry-run, archive and delete-after policies;
active/nonterminal sessions and referenced blobs are protected. GC is mark/sweep over authoritative
artifact references. Capacity thresholds produce doctor warnings before mutation.

Background starts are persisted as schema v6 operations before a detached worker is launched. Workers use
leases and monotonic fencing tokens, heartbeat while the backend is active, and may commit events or a
terminal result only while holding the current fence. A new MCP server launches queued or expired
operations but leaves live leases alone. Recovery is at-least-once: the stable bridge session ID is the
idempotency key and every retry attempt is observable. The runtime does not claim exactly-once semantics for
arbitrary Skill side effects outside its transaction boundary.

Doctor checks Python/SQLite, schema/integrity, writable state, Codex/Claude versions, MCP handshake,
capability generated-view drift, package API and capacity. Results are stable JSON with PASS/WARN/FAIL.

### Release gates

The release runner enumerates unit, contract, integration, differential, characterization, soak, e2e and
release suites explicitly. A required suite with zero discovered tests fails. Live provider gates are
separate and require credentials; live host and platform gates record their environment. Frozen local SLOs:

- Runtime MCP in-process dispatch p95 under 50 ms for 500 operations.
- 1000-event page query p95 under 100 ms.
- Ten-turn repeated input byte reduction at least 50 percent.
- Built-in compressor savings at least 30 percent with 100 percent semantic corpus success.
- Fixed 20-session workload has zero corruption, cross-session events or duplicate terminals.

## Error Handling

Unknown tools, stale cursors, duplicate terminal writes, recursive lineage, quota overload, compressor
exceptions, corrupt blobs, unsafe retention targets and unsupported host actions fail explicitly. Cancel is
idempotent. Backend exceptions become failed events and never successful results.

## Migration And Rollback

Schema v5 adds runtime bridge sessions and delivery events. Schema v6 adds durable bridge operations without
rewriting v5 rows. Migrations are additive and transactional. Rollback disables P1.4 services and installs
the `0.5.0` wheel; v5/v6 rows remain exportable and
P1.0-P1.3 tables are not deleted. Release rehearsal upgrades a v4 fixture to v6 and proves the old wheel can
still read its owned tables after rollback.

## Test Strategy

- Runtime MCP protocol and backend contract tests, lineage loop fixtures, question/progress/result/cancel.
- Codex/Claude bundle validation and symmetric stdio MCP E2E.
- Context budget boundaries, ten-turn benchmark, compressor semantic/fallback A/B.
- Queue/quota overload, event paging, retention dry-run/archive/GC and doctor golden tests.
- Explicit release runner, clean venv wheel, v4 upgrade/rollback and platform CI definition validation.
- Full P1.0-P1.3, legacy 57, real Codex/Claude differential and 20-session regressions.
- Detached worker survival across MCP server exit, expired-lease replay, concurrent claim fencing and one
  terminal result under cancellation/retry races.
