# Universal Agent Runtime Development Rules

## Productization Gates

- Every behavior change must reference an OpenSpec target ID and capability ID.
- Write and run a failing test before production code, then record RED, GREEN, and regression evidence.
- Use `capabilities/catalog.yaml` as the canonical compatibility ledger. Do not raise maturity without a
  named test and OpenSpec evidence reference.
- Run required suites through explicit discovery. A required suite discovering zero tests is a release
  failure, even when the test command exits zero.
- Separate hermetic, recorded, live-provider, live-host, platform, and soak evidence. Missing credentials or
  unavailable platforms are blockers or unverified gates, never silent skips or inferred passes.
- Preserve fail-closed outcomes, one terminal result, idempotency, migration rollback, and 20-session state
  integrity for every shared runtime change.
- Keep vendor behavior in format/provider/host/tool adapters. Do not add vendor branches to execution,
  outcome, orchestration, or state kernels.
- Preserve mixed Claude/Codex declarations as a union unless a deterministic conflict is reported.
- Use repository-relative paths in committed files. Use environment variables for installation-specific
  state, workspace, executable, and credential paths.
- Update doctor, operations, release, retention, compatibility, and rollback documentation when their public
  contract changes.

## Completion

An OpenSpec task may be checked only after its acceptance command exits zero and evidence is recorded. A
phase may be called production-ready only when its platform and live gates have current release evidence.
