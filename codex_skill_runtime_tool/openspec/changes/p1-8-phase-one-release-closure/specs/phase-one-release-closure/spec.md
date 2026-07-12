## ADDED Requirements

### Requirement: Every required phase-one capability has exact closure evidence

The project SHALL classify every required P1 capability blocker as local, recorded, live-provider, live-host
or platform work and SHALL bind a maturity increase to production code, a named automated test and OpenSpec
evidence.

#### Scenario: Release suite passes while capability blockers remain
- **WHEN** the aggregate release suite exits zero but phase-exit reports one or more blockers
- **THEN** phase one remains open
- **AND** the exact blocker IDs and missing acceptance are retained in release evidence

### Requirement: Locally executable phase-one contracts are completed before release

The project SHALL complete vendor-neutral correctness, state, session, performance, tool, MCP, format and
orchestration contracts that do not require an unavailable external provider, platform or host UI.

#### Scenario: A local blocker has no named test
- **WHEN** a required local capability lacks a named acceptance test or evidence reference
- **THEN** closure validation fails before catalog maturity can increase

### Requirement: External evidence cannot be inferred from local fixtures

The project SHALL require current, directly observed evidence for official provider live calls, real Codex
App or Claude Code user threads, host UI interaction and operating-system matrix runs.

#### Scenario: External surface is unavailable
- **WHEN** a required credential, user-thread surface, UI host or operating system is unavailable
- **THEN** its capability remains below release maturity with an explicit external gate
- **AND** recorded fixtures or local emulation do not satisfy that gate
