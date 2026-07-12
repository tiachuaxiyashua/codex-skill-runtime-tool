## 1. Contract and baseline
- [x] 1.1 Freeze targets, capabilities, versions, protocol tools, schema v6 and rollback.
- [x] 1.2 Freeze corpus and SLOs before implementation.
- [x] 1.3 Validate OpenSpec/evidence.

## 2. Runtime MCP TDD
- [x] 2.1 Write service/protocol/lineage/question/progress/result/cancel tests and observe RED.
- [x] 2.2 Implement Runtime MCP service, stdio server, persistence and backend adapter.
- [x] 2.3 Scaffold/validate Codex and Claude integration bundles and run symmetric E2E.

## 3. Performance and limits TDD
- [x] 3.1 Write context budget, incremental replay and compressor semantic/fallback tests.
- [x] 3.2 Implement ContextAssembler, ResultCompressor, pagination, queue and quota.
- [x] 3.3 Run frozen benchmark and record p50/p95, savings and correctness.
- [x] 3.4 Add one production composition root which wires ConversationService, provider/host adapters,
  ToolProviderRegistry, ContextAssembler and ResultCompressor into the supported CLI/MCP execution path.
- [x] 3.5 Add schema v6 durable background operations, detached worker launch, lease heartbeat/fencing,
  expired-operation replay and server-restart E2E evidence.

## 4. Product operations TDD
- [x] 4.1 Write retention/GC/capacity and doctor golden tests.
- [x] 4.2 Implement schema v6, retention service, doctor and stable CLI/public API.
- [x] 4.3 Add release runner, CI matrix, operations/release/rollback documentation.

## 5. Assess and close
- [x] 5.1 Run all explicit suites, legacy selftest, real host differential and 20-session gate.
- [x] 5.2 Build/install/upgrade/rollback `v1.0.0` candidate and record platform/live blockers.
- [x] 5.3 Update catalog/generated views only where acceptance is proven.
- [x] 5.4 Record PDCA, expert review, rollback and maturity; keep active because release gates do not permit archive.
