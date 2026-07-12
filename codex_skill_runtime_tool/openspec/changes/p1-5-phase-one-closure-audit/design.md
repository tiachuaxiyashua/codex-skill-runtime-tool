## Context

The canonical catalog currently marks several capabilities `MISSING` even though archived OpenSpec evidence
names direct contract or differential tests. Other entries have partial protocol implementations but do not
meet their full acceptance. A green release suite is not sufficient to infer either state.

## Decisions

### Evidence reconciliation

A maturity increase requires all three: production code on the supported composition path, a named automated
test, and an OpenSpec evidence reference. `SUPPORTED` means the frozen local contract is met. `VERIFIED`
additionally requires the acceptance's real differential/live/soak evidence. Partial protocol families remain
`PARTIAL` even when one happy-path test passes.

### Agent execution

Direct and nested Agents run through `StrictActionLoop` and `ToolProviderRegistry`. Nested delegation has a
maximum depth of four, propagates child failure as a required tool failure, and namespaces every Agent loop's
artifacts so parent and child evidence cannot overwrite each other.

### Closure boundary

Local implementation completion and macOS release-candidate evidence are separate from cross-platform and
live-host production readiness. `PRD-04`, official provider live gates, and real Codex App/Claude user-thread
reverse invocation remain open until those environments produce current evidence.

## Rollback

Restore the previous runtime/action-loop files and catalog, regenerate views, and reinstall the prior wheel.
No persisted schema rows are deleted.
