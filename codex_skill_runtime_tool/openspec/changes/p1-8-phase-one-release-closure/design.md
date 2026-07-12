## Context

The supported runtime already has 209 passing hermetic release tests, frozen Claude/Codex differential
fixtures, native provider adapters, host continuity, MCP session support, orchestration services and a
SQLite/WAL state kernel. The canonical catalog nevertheless contains 102 required phase-one blockers. Some
are real missing behavior, some have production code but incomplete acceptance coverage, and some require an
external environment that is not available in a local worktree.

## Decisions

### Closure matrix

Every P1 capability receives one closure classification:

- `LOCAL_IMPLEMENTATION`: production behavior and acceptance can be completed hermetically.
- `RECORDED_CONFORMANCE`: a versioned recorded or local-CLI differential is sufficient for `SUPPORTED` but
  not `VERIFIED`.
- `LIVE_PROVIDER`: official provider credentials and current live evidence are mandatory.
- `LIVE_HOST`: a real Codex App or Claude Code user thread, host UI, or native automation is mandatory.
- `PLATFORM`: current macOS, Linux and Windows execution evidence is mandatory.

Catalog maturity changes only after the named test and this evidence document both exist. A missing external
gate remains a blocker; it is never converted to a local pass.

### Four implementation batches

Batch A owns vendor-neutral correctness, events/evidence, sessions, performance, ToolProvider and product
surfaces. Batch B owns provider and host behavior. Batch C owns format, Hook and MCP protocol behavior. Batch
D owns orchestration and background behavior. Vendor-specific parsing and transport stay in adapters; shared
execution, outcome, state and orchestration kernels remain vendor-neutral.

### Release decision

`phase-exit` is the only formal phase close command. The ordinary release suite proves regression safety but
cannot override a remaining capability blocker. The local worktree may be described as a trusted-content
release candidate only when local gates pass; production-ready requires all live and platform gates.

## Rollback

Stop daemon and detached workers, back up SQLite/WAL/SHM plus blobs and plugin packages, reinstall the prior
wheel, restore the pre-change database snapshot, regenerate catalog views from the prior catalog, and run the
N-1 doctor before accepting traffic.
