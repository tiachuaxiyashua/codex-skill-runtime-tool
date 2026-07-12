## 1. Audit

- [x] 1.1 Compare every phase-one `MISSING/PARTIAL` entry with production code, named tests, and archived evidence.
- [x] 1.2 Record external gates that cannot be inferred from local tests.

## 2. Agent correctness TDD

- [x] 2.1 Observe RED for direct Agent tool execution and nested Agent structured execution.
- [x] 2.2 Route both through the unified action loop and observe GREEN.
- [x] 2.3 Observe RED for recursive fail-open and transcript overwrite; add bounded failure propagation and namespaced evidence.

## 3. Core closure TDD

- [x] 3.1 Add deterministic state replay contract and implementation.
- [x] 3.2 Add provider capability-routing/fallback contract and implementation.
- [x] 3.3 Reconcile catalog maturity and regenerate target views.

## 4. Assess and close

- [x] 4.1 Run release, differential, soak, selftest, benchmark, compile, OpenSpec, catalog, generated and evidence gates.
- [x] 4.2 Rebuild wheel; run clean install, doctor, MCP and N-1 rollback rehearsal.
- [x] 4.3 Update evidence, checklist and expert review without claiming unavailable external gates.
