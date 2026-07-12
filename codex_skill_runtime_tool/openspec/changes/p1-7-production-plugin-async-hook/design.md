## Context

Schema v7 records immutable plugin package metadata, current/rollback state, authorization and lifecycle
events. It does not copy or validate package contents. Async hook rows store event payloads and support
idempotency, leasing and terminal state, but `HookDispatcher` does not dispatch to them and no worker executes
their requests.

## Decisions

### Plugin package store

The package store lives below the configured runtime state root. Directory and zip inputs are copied to a
temporary sibling directory, validated through both Claude and Codex format adapters, hashed from canonical
relative path/content tuples, then atomically renamed to `plugins/packages/<digest>`. Zip extraction rejects
absolute paths, parent traversal, links and special files. At least one `.claude-plugin/plugin.json` or
`.codex-plugin/plugin.json` is required and its name/version must match the lifecycle request.

An active pointer is a small JSON file written by atomic replace, not a symlink, for Windows portability. A
reconciler derives it from committed lifecycle state after crash. Database state remains authoritative;
uncommitted copied packages are garbage-collectable and cannot become active.

### Durable asynchronous hook execution

`HookDispatcher` receives an `AsyncHookService` and launcher. An `async: true` command or prompt handler is
serialized before `fire()` returns. The immediate `HookResult` is non-blocking and names the run ID; async
hooks never synchronously alter a pre-tool decision or updated input.

Workers claim by lease/fencing token, execute the persisted request with bounded timeout, and commit one
structured terminal result. Cancellation wins over late completion. On composition startup, queued work and
expired claims are recovered and launched. Worker execution is isolated from caller stack state and uses only
persisted JSON-compatible input.

### Phase exit

`phase-report` remains an inventory view. A separate `phase-exit` command fails unless every required phase
capability reaches its configured release maturity and every external gate has evidence. It prints exact
capability IDs and gate reasons, preventing closure from being inferred from aggregate counts.

## Rollback

Stop workers, retain schema v8 rows and package store, restore the pre-upgrade database and reinstall the
previous wheel. Active pointer reconciliation is disabled before running an older binary.
