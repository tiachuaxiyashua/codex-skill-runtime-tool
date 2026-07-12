## Why

`JobRegistry` and several session projections use unlocked whole-file read-modify-write. Concurrent writers
can lose updates or produce invalid JSON. Phase-one orchestration cannot be reliable on that foundation.

This change implements target `P1-08` and capabilities `STA-01` through `STA-07`, plus `KRN-06`, `KRN-07`,
`COR-05`, and `COR-08` where directly proven.

## What Changes

- Add SQLite schema v1, WAL connections, migrations, repositories, and integrity checks.
- Add ordered/idempotent events, transactional jobs, session snapshots, artifacts, and workflow records.
- Add lease claim/heartbeat/release with monotonically increasing fencing tokens and stale recovery.
- Add atomic content-addressed blob storage with SHA-256 verification and reference metadata.
- Add idempotent legacy JSON/session import with backup manifest and rollback export.
- Migrate JobRegistry and RuntimeSession writes to SQLite while retaining legacy files as compatibility views.
- Add migration/recovery tests and a fixed 20-session concurrency/kill workload.

## Capabilities

### New Capabilities

- `transactional-state`: Defines durable state, migration, leases, recovery, blobs, and bounded concurrency.

### Modified Capabilities

- `execution-outcome`: Terminal outcomes are persisted atomically with session state.
- `runtime-ir`: Runtime events, artifacts, and evidence receive durable identities and sequence numbers.

## Impact

- New `runtime/state/` package and integration/soak tests.
- `runtime/jobs.py` and `runtime/session.py` use the repository; legacy files remain readable projections.
- State root gains `runtime.db`, `blobs/`, `backups/`, and migration metadata.
