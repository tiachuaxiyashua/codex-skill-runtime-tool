## 1. OpenSpec contract

- [x] 1.1 Freeze target/capability IDs, states, reduction rules, compatibility, migration, and rollback.
- [x] 1.2 Add required failure, optional/recovered, cancellation, unknown, and surface scenarios.
- [x] 1.3 Run OpenSpec strict and evidence validation.

## 2. Characterization RED

- [x] 2.1 Add a fake strict-loop probe for `ERROR` followed by claimed `final`.
- [x] 2.2 Observe the current result report `FINAL`/success despite the error.

## 3. Outcome model and reducer RED-GREEN

- [x] 3.1 Write transition and reduction table tests first.
- [x] 3.2 Observe RED because `runtime.outcomes` is absent.
- [x] 3.3 Implement immutable outcome, transitions, observations, recovery, and fail-closed reduction.
- [x] 3.4 Run state-machine/reducer tests to GREEN.

## 4. Integration RED-GREEN

- [x] 4.1 Write gate/surface projection tests before changing callers.
- [x] 4.2 Integrate action loop, gates, and every strict runtime path with one outcome.
- [x] 4.3 Make characterization and surface tests GREEN without weakening assertions.

## 5. Assess and close

- [x] 5.1 Run new tests, full unit/characterization discovery, compileall, governance, strict/evidence, and legacy selftest.
- [x] 5.2 Record PDCA, unresolved gaps, migration, and rollback evidence.
- [x] 5.3 Update capability maturity/evidence and generated views only where proven.
- [x] 5.4 Archive and validate all specs.
