## 1. Contract
- [x] 1.1 Freeze schema, transaction, ordering, lease, blob, migration, rollback, and workload contracts.
- [x] 1.2 Add behavioral and fault scenarios.
- [x] 1.3 Run strict/evidence validation.

## 2. Database/migration TDD
- [x] 2.1 Write empty/v0/reopen/integrity and legacy import/rollback tests.
- [x] 2.2 Observe RED because `runtime.state` is absent.
- [x] 2.3 Implement database, migrations, repository, importer, and rollback export.
- [x] 2.4 Run migration/recovery tests to GREEN.

## 3. Lease/blob TDD
- [x] 3.1 Write claim race/fencing/recovery and CAS concurrency/corruption tests.
- [x] 3.2 Observe RED, implement leases/blobs, and run GREEN.

## 4. Legacy integration TDD
- [x] 4.1 Add JobRegistry/RuntimeSession compatibility and concurrency tests.
- [x] 4.2 Migrate authoritative writes to repository while retaining compatibility projections.
- [x] 4.3 Run legacy and new integration tests to GREEN.

## 5. Twenty-session reliability
- [x] 5.1 Implement frozen fast and duration-controlled soak workload.
- [x] 5.2 Run fast workload and fault/recovery assertions to GREEN.
- [x] 5.3 Run at least 30-minute release soak with kill injection and record wall time/RTO.

## 6. Assess/close
- [x] 6.1 Run all new/full tests, integrity, compile, governance, OpenSpec/evidence, and legacy selftest.
- [x] 6.2 Record PDCA, unresolved gaps, backup/rollback, and maturity decisions.
- [x] 6.3 Update catalog/generated views only where proven.
- [x] 6.4 Archive and validate all specs.
