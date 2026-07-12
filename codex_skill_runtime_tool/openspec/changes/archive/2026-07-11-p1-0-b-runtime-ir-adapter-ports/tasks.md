## 1. OpenSpec contract

- [x] 1.1 Freeze target IDs, capability IDs, Runtime IR version, Python version, merge semantics, ports, migration, and rollback.
- [x] 1.2 Add behavioral requirements and failure scenarios.
- [x] 1.3 Run OpenSpec strict and evidence validation.

## 2. Runtime IR red-green cycle

- [x] 2.1 Write round-trip and validation tests for all stable type names before production modules.
- [x] 2.2 Observe RED because `runtime.ir` is absent.
- [x] 2.3 Implement models, canonical schema serialization, extension preservation, and hashing.
- [x] 2.4 Run round-trip tests to GREEN and refactor without changing behavior.

## 3. Merge red-green cycle

- [x] 3.1 Write permutation, union, identity, provenance, and scalar-conflict tests.
- [x] 3.2 Observe RED because deterministic merge is absent.
- [x] 3.3 Implement canonical identity, recursive merge, source ordering, and diagnostics.
- [x] 3.4 Run merge tests to GREEN.

## 4. Ports and registry red-green cycle

- [x] 4.1 Write fake-adapter and dependency-direction tests.
- [x] 4.2 Observe RED because ports/registry are absent.
- [x] 4.3 Implement four Protocol ports and category-aware registry.
- [x] 4.4 Run port, registry, and architecture tests to GREEN.

## 5. Assess and close

- [x] 5.1 Run all new unit tests, full unit discovery, compileall, catalog/generation, OpenSpec strict/evidence, and legacy selftest.
- [x] 5.2 Record PDCA cycles, command results, unresolved gaps, and rollback.
- [x] 5.3 Update catalog maturity/evidence and generated views only where completion gates are proven.
- [x] 5.4 Archive the change and validate all active specs.
