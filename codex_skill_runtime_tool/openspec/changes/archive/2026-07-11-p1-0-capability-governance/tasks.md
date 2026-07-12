## 1. OpenSpec contract

- [x] 1.1 Record targets, capability ranges, frozen versions, non-goals, migration, and rollback.
- [x] 1.2 Add behavioral requirements and scenarios for catalog governance.
- [x] 1.3 Run strict OpenSpec validation and record the command in evidence.

## 2. Catalog red-green cycle

- [x] 2.1 Write catalog validation and migration tests before production code.
- [x] 2.2 Run tests and observe failure because catalog tooling is absent.
- [x] 2.3 Implement catalog schema, loader, validator, and 158-entry migration.
- [x] 2.4 Run unit and migration tests to green.

## 3. Generated views red-green cycle

- [x] 3.1 Write deterministic generation and drift tests before generator code.
- [x] 3.2 Observe the generator tests fail for the expected missing behavior.
- [x] 3.3 Implement HTML payload and ledger summary generation/check.
- [x] 3.4 Run generator tests and browser smoke to green.

## 4. OpenSpec evidence gate

- [x] 4.1 Write failing tests for missing target IDs, capability IDs, versions, and evidence.
- [x] 4.2 Implement the change-evidence validator and run tests to green.
- [x] 4.3 Update project rules to switch from transitional HTML IDs to catalog IDs.

## 5. Assess and close

- [x] 5.1 Run unit, migration, generation, OpenSpec strict, compile, and legacy selftest suites.
- [x] 5.2 Run capability page desktop/mobile smoke and accessibility checks.
- [x] 5.3 Record complete evidence, unresolved gaps, and rollback instructions.
- [x] 5.4 Update target-ledger checkboxes only for requirements proven by evidence.
