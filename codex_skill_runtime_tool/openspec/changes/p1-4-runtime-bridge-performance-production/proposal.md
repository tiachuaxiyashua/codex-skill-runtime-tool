## Why

P1.0-P1.3 provide format adapters, fail-closed outcomes, transactional state, native host/provider
continuity, MCP clients, ToolProviders and orchestration. The runtime is still not callable as a standard
tool by Codex or Claude, has no bounded host event bridge, no release-grade context/result policy, and no
single doctor/retention/release gate. This prevents targets `P1-09`, `P1-10`, `P1-11`, and `P1-12` from
closing.

This change implements capabilities `MCP-13`, `MCP-14`, `BG-07`, `STA-08`, `STA-09`, `PER-01` through
`PER-09`, and `PRD-01` through `PRD-12` to the extent directly verifiable on the current platform.

## What Changes

- Add a standard stdio Runtime MCP server with discovery, compatibility, start, continue, answer, events,
  cancel and artifacts tools.
- Add routing lineage/depth checks and persisted host correlation for question/progress/result round-trip.
- Add Codex and Claude integration bundles which invoke the same Runtime MCP contract.
- Add incremental context assembly, deterministic result compression, pagination, backpressure and quota.
- Add retention/GC/capacity, compatibility doctor, explicit release test discovery and benchmark evidence.
- Add install/upgrade/rollback runbooks and macOS/Linux/Windows CI definitions.
- Add an additive schema v6 durable operation queue so background work survives MCP server restarts.

## Impact

- New `runtime/services/runtime_mcp_server.py`, context/compression/limits/retention/doctor services.
- New `integrations/`, `benchmarks/`, `tests/e2e/`, `tests/release/`, `docs/operations/`, and CI matrix.
- New additive SQLite migrations through v6. Existing P1.0-P1.3 APIs and legacy CLI remain compatibility facades.
