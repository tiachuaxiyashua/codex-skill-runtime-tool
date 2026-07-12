## 1. Contract
- [x] 1.1 Freeze MCP versions, ToolProvider, orchestration/background state and capability targets.
- [x] 1.2 Freeze recovery, cancellation, deduplication, migration and rollback scenarios.
- [x] 1.3 Validate OpenSpec/evidence.

## 2. MCP TDD
- [x] 2.1 Write negotiated session/conformance/server-request tests and observe RED.
- [x] 2.2 Implement stateful MCP session, capability families and metadata.
- [x] 2.3 Implement progress/cancel/tasks/reconnect supervision and run GREEN.

## 3. ToolProvider TDD
- [x] 3.1 Write shared contract tests and observe RED.
- [x] 3.2 Adapt runtime/browser and implement virtual computer reference backend.
- [x] 3.3 Verify action/event/screenshot artifacts and cancel/timeout.

## 4. Orchestration TDD
- [x] 4.1 Write Workflow DAG/cache/restart/failure tests and observe RED.
- [x] 4.2 Implement schema v3 and Workflow service.
- [x] 4.3 Implement Team/message/handoff and Goal evidence services test-first.

## 5. Background TDD
- [x] 5.1 Write Monitor/Channel/Automation recovery tests and observe RED.
- [x] 5.2 Implement process lines, channel dedup/offset/ack/replay and due triggers.
- [x] 5.3 Run one real E2E per high-level mechanism.

## 6. Assess/close
- [x] 6.1 Run MCP/tool/orchestration/full/legacy/package/20-session gates.
- [x] 6.2 Record PDCA, degradation, rollback and maturity decisions.
- [x] 6.3 Update catalog/generated views only where proven.
- [x] 6.4 Build `v0.5.0-internal`, archive and validate all specs.
