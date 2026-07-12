## Context

Phase one has a working provider/host/session composition root, format adapters, orchestration services,
runtime MCP bridge, and a 20-session transactional state layer. The remaining local service gaps sit above
the existing SQLite/WAL repository. Several catalog entries are stale bookkeeping rather than absent code.

## Decisions

### Closure reporting

Phase membership derives from `milestone` (`P1` or `P1.*`), not localized prose in `phase`. Reports are
stable by capability ID and expose all maturity counts plus exact missing IDs.

### Plugin lifecycle

Plugin packages are immutable source snapshots identified by name/version/digest. Lifecycle mutations are
transactional. Upgrade saves a rollback checkpoint; uninstall is a soft lifecycle record and does not erase
audit history. Dependencies and app/connector authorization remain explicit status, never inferred from
filesystem presence.

### Asynchronous hooks

Dispatch persists input and correlation before work can start. Workers claim by lease/fencing token. A
cancelled or terminal hook cannot be overwritten by late completion. Expired claims are recoverable after
restart; duplicate dispatch with one idempotency key returns the original run.

### MCP Apps

UI resources use the MCP resource contract plus explicit tool-to-view metadata. Hosts with UI capability
receive resource and message events; headless hosts receive the same tool result and artifact references with
an explicit `DEGRADED` presentation status. UI presentation cannot change the tool execution outcome.

### Evidence boundary

`PARTIAL` may represent implemented local behavior whose complete live acceptance remains open. `SUPPORTED`
requires the frozen local contract. `VERIFIED` requires all acceptance environments. No local fixture is used
to claim an official provider call, a real user-thread invocation, a host UI observation, or another OS.

## Rollback

Disable the new services, retain their schema rows, restore the prior catalog/generated views, and reinstall
the previous wheel. Schema rollback exports lifecycle/hook/app records before restoring the prior database.
