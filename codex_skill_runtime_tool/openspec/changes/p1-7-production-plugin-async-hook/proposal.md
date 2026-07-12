## Why

P1.6 established transactional plugin lifecycle state and an asynchronous hook ledger, but completion audit
shows both remain detached from their real execution surfaces. Plugin install does not materialize a verified
package or active version. `HookDispatcher` preserves `async: true` as metadata but still executes handlers
synchronously. These gaps prevent targets `P1-02`, `P1-03`, `P1-08`, and `P1-12` from closing.

This change implements capabilities `FMT-10` and `HOK-05` on the supported composition path and adds a strict
phase-exit report that cannot equate `MISSING=0` with phase completion.

## What Changes

- Materialize directory and zip plugin packages into a content-addressed package store after manifest and
  path validation; switch the active version atomically and preserve rollback/uninstall history.
- Make plugin lifecycle database state and filesystem activation one recoverable operation with reconciliation
  after interruption.
- Route `HookDispatcher` handlers declaring `async: true` into the durable hook service instead of executing
  them inline.
- Persist executable handler request, event/session correlation, timeout, environment and source provenance;
  execute via lease-fenced workers and preserve one terminal result.
- Recover queued and expired asynchronous hooks when a production composition starts.
- Add a phase-exit report that lists every non-`VERIFIED` phase capability and its unmet acceptance evidence.

## Impact

Schema v8, plugin and asynchronous hook services, HookDispatcher and composition wiring, CLI worker surface,
focused tests, capability catalog, generated views, operations documentation and release package.
