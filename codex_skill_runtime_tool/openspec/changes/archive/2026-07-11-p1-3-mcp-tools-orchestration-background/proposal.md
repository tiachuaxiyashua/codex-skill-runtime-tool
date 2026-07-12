## Why

The legacy runtime can call MCP tools/resources and emulate workers/background state, but it creates a new
MCP connection per call, lacks bidirectional sampling/elicitation/roots/tasks, has no unified ToolProvider,
and does not execute recoverable Workflow/Team/Goal/Channel/Automation state machines.

This change implements targets `P1-13` and `P1-14`, capabilities `MCP-01` through `MCP-18`, `ORC-01`
through `ORC-11`, `BG-01` through `BG-07`, and `TLS-01` through `TLS-11` where reference backends exist.

## What Changes

- Add persistent negotiated MCP sessions with bidirectional requests, progress/cancel, tasks and supervision.
- Add a stable ToolProvider contract and runtime/browser/computer reference providers.
- Add persistent Workflow DAG, Team, Goal, Monitor, Channel and Automation services.
- Add SQLite schema v3 for orchestration/background state, deduplication, cursors and recovery.
- Add executable E2E fixtures for every high-level mechanism and explicit degradation for missing host backends.

## Impact

- New `runtime/adapters/tools/`, `runtime/orchestration/`, and protocol/session tests.
- Existing `runtime/mcp.py`, tool executor, browser, workers and jobs remain compatibility facades.
- Additive database migration; rollback disables new services without deleting legacy projections.
