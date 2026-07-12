## 1. Contract/version freeze
- [x] 1.1 Freeze targets/capabilities, Claude 2.1.177, Codex 0.142.4 stable/experimental, field reports, merge, migration, and rollback.
- [x] 1.2 Add behavioral, unknown, experimental, mixed, and differential scenarios.
- [x] 1.3 Validate OpenSpec/evidence.

## 2. Claude adapter TDD
- [x] 2.1 Write versioned fixture/golden/field-coverage tests before adapter.
- [x] 2.2 Observe RED, implement Claude compilation, run GREEN.
- [x] 2.3 Run required local Claude differential without silent skips.

## 3. Codex adapter TDD
- [x] 3.1 Write stable/experimental fixture and field-coverage tests before adapter.
- [x] 3.2 Observe RED, implement Codex compilation, run GREEN.
- [x] 3.3 Run app-server schema/plugin/interface differential without silent skips.

## 4. Mixed compiler TDD
- [x] 4.1 Write complement/conflict/permutation/planner/snapshot tests.
- [x] 4.2 Observe RED, implement discovery/compiler/planner, run GREEN.

## 5. Assess/close
- [x] 5.1 Run differential/contract/full tests, compile, governance, strict/evidence, and legacy selftest.
- [x] 5.2 Record field coverage, PDCA, gaps, rollback, and maturity decisions.
- [x] 5.3 Update catalog/generated views only where proven.
- [x] 5.4 Archive and validate all specs.
