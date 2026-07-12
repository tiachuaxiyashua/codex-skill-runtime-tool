## Context

The runtime needs reliable bounded concurrency for 20 active sessions, not an unbounded distributed system.
Python's standard SQLite binding provides transactions, WAL readers/writers, crash recovery, and portable
deployment without an external service.

## Goals / Non-Goals

**Goals:** schema v1, WAL, transactional repositories, per-session order, idempotency, lease fencing,
heartbeat/recovery, CAS blobs, legacy import/backup/rollback, and 20-session fault testing.

**Non-Goals:** multi-host database clustering, unbounded throughput, deleting legacy compatibility views,
retention/quota policy (`STA-08/09`), or full workflow replay (`COR-08`).

## Decisions

### Database and schema

`state/runtime.db` uses WAL, foreign keys, synchronous NORMAL, a 30-second busy timeout, explicit
`BEGIN IMMEDIATE` for writes, and one connection per transaction. Schema v1 contains migrations,
sessions, threads, turns, items, events, tool_calls, workflows, jobs, artifacts, blobs, leases, and imports.
Timestamps are UTC ISO-8601. JSON columns use canonical JSON text.

### Ordering and idempotency

Event sequence allocation occurs inside the same immediate transaction as insert. `(session_id, sequence)`
and `(session_id, idempotency_key)` are unique. Repeating an idempotency key returns the original event;
different sessions progress independently.

### Leases and fencing

Claim runs under an immediate transaction. A free/expired resource increments its persisted fencing token.
Heartbeat and release require resource, owner, and token; stale owners cannot mutate a newer lease.
Recovery classifies expired running jobs as interrupted and retryable only when policy permits.

### Blobs

SHA-256 is computed before write. Content is written to a same-filesystem temporary file, fsynced, and
atomically replaced at `blobs/sha256/<prefix>/<digest>`. Existing content is verified. Metadata/ref counts
are transactional; readers verify size/hash on request.

### Legacy migration window

Importer creates a timestamped backup manifest and copies source files before parsing. Imports are keyed by
source path plus content hash and are idempotent. SQLite is authoritative after import. Session JSONL and UI
files remain compatibility projections until P1.4; rollback exports current jobs and restores backed-up files.

### Workload

The fixed workload has 20 sessions: 5 conversation/event, 5 tool/job/blob, 4 MCP-shaped event streams,
3 workflow state, and 3 pause/resume/cancel. The fast profile runs all operations with barriers and worker
replacement. The release profile runs at least 30 minutes, injects worker termination every 10 minutes, and
checks zero corruption, crosstalk, missing terminal outcomes, duplicate idempotent effects, or integrity errors;
recovery RTO must be at most 60 seconds.

## Error Handling

Database errors roll back. Busy retries use SQLite timeout, not application spin. Stale fencing raises
`LeaseConflict`; blob mismatch raises `BlobIntegrityError`; malformed legacy files are backed up, reported,
and never marked imported. Migration failure leaves the previous schema version intact.

## Migration And Rollback

Startup migration is additive and idempotent. Before legacy import, source files are copied to `backups/`.
Rollback stops writers, exports SQLite jobs/sessions to legacy JSON, validates output, restores requested
backup, and renames (never silently deletes) `runtime.db` and WAL sidecars.

## Test Strategy

- Migration from empty/v0 and idempotent reopen; malformed legacy input and rollback export.
- WAL/integrity/foreign-key checks and concurrent event/job writes.
- Lease race, stale heartbeat/release, expiry/reclaim, and interrupted recovery.
- Blob deduplication, atomic concurrent put, corruption detection, and reference persistence.
- Fast 20-session test on every change; duration-controlled release soak with kill injection evidence.
