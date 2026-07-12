## 1. Contract

- [x] 1.1 Validate this OpenSpec change strictly.
- [x] 1.2 Add phase-exit RED tests proving `MISSING=0` does not imply closure.

## 2. Plugin package materialization TDD

- [x] 2.1 Observe RED for directory/zip validation, traversal rejection, content hash and atomic activation.
- [x] 2.2 Implement package store, lifecycle activation, rollback/uninstall and crash reconciliation.
- [x] 2.3 Observe GREEN across restart, concurrent install and failed materialization cases.

## 3. Durable async Hook TDD

- [x] 3.1 Observe RED proving `HookDispatcher` still executes `async: true` inline.
- [x] 3.2 Persist executable requests and implement lease-fenced worker execution/cancellation.
- [x] 3.3 Wire production runtime/composition recovery and prove process-restart completion.

## 4. Assess and close

- [x] 4.1 Run focused, release, differential, soak, legacy, benchmark and package gates.
- [x] 4.2 Reconcile catalog and target ledger only to directly proven maturity.
- [x] 4.3 Record PDCA, rollback, external gates and multi-dimensional expert review.
