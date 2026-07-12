# transactional-state Specification

## Purpose
TBD - created by archiving change p1-0-d-sqlite-wal-twenty-sessions. Update Purpose after archive.
## Requirements
### Requirement: State writes are transactional

The runtime SHALL persist shared session, event, job, workflow, artifact, and lease state in a versioned
SQLite/WAL database and SHALL pass SQLite integrity and foreign-key checks.

#### Scenario: Concurrent writers update jobs

- **WHEN** multiple threads create and update distinct jobs concurrently
- **THEN** every committed job remains readable and the database is valid

### Requirement: Session events are ordered and idempotent

The runtime SHALL allocate event sequence numbers transactionally per session and SHALL deduplicate repeated
idempotency keys without duplicating side effects.

#### Scenario: Same event is retried

- **WHEN** the same session and idempotency key are appended more than once
- **THEN** callers receive the original event and only one row exists

### Requirement: Claims use lease fencing

The runtime SHALL protect claimed jobs/resources with owner, expiry, heartbeat, and monotonically increasing
fencing token checks.

#### Scenario: Expired owner heartbeats after reclaim

- **WHEN** a new owner reclaims an expired lease and the old owner sends a heartbeat
- **THEN** the old heartbeat is rejected and cannot extend or release the new lease

### Requirement: Large content is content-addressed

The runtime SHALL store large transcript/tool/artifact content by verified SHA-256 reference using atomic
same-filesystem replacement.

#### Scenario: Concurrent writers store identical content

- **WHEN** multiple writers put the same bytes
- **THEN** they receive one digest, one valid content file, and consistent metadata

### Requirement: Legacy state migration is recoverable

The runtime SHALL back up legacy inputs, import them idempotently, report malformed inputs, and provide a
validated rollback export without deleting the source automatically.

#### Scenario: Import is repeated

- **WHEN** the importer sees the same source path and content hash again
- **THEN** it performs no duplicate inserts and reports the existing import record

### Requirement: Twenty sessions remain reliable under faults

The runtime SHALL support the frozen 20-session workload for at least 30 minutes with periodic worker
termination, recovery RTO at most 60 seconds, and zero corruption, crosstalk, lost terminal states, or
duplicate idempotent effects.

#### Scenario: Worker is terminated during workload

- **WHEN** the test terminates a worker and starts its replacement
- **THEN** expired work is reclaimed with a newer fencing token and all sessions reach one terminal state
