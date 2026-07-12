## ADDED Requirements

### Requirement: Phase closure is machine-derived

The runtime SHALL derive release-phase capability membership from canonical milestones and SHALL report exact
maturity counts and missing IDs in deterministic order.

#### Scenario: Phase one report is generated
- **WHEN** the catalog report is requested for `P1`
- **THEN** it includes `P1` and `P1.*` milestones
- **AND** excludes later phases and deferred security work

### Requirement: Plugin lifecycle is transactional

The runtime SHALL persist plugin install, enable, disable, dependency, authorization, upgrade, rollback and
uninstall state with immutable source/version identity and audit history.

#### Scenario: Upgrade is rolled back after restart
- **WHEN** a plugin upgrades and a new runtime process requests rollback
- **THEN** the prior version and enabled state are restored without losing lifecycle history

### Requirement: Asynchronous hooks are durable and terminal

Asynchronous hook dispatch SHALL persist input and correlation before execution, deduplicate idempotency keys,
use lease fencing, recover expired claims, propagate cancellation, and commit exactly one terminal result.

#### Scenario: Cancel races with late hook completion
- **WHEN** cancellation commits before a worker result
- **THEN** the hook remains cancelled and the stale result is rejected

### Requirement: MCP Apps preserve tool semantics across UI and headless hosts

MCP Apps SHALL bind tools to UI resources, bridge correlated messages and artifact references, and provide an
explicit headless fallback without changing the underlying tool outcome.

#### Scenario: UI resource is invoked on a headless host
- **WHEN** a bound tool returns successfully and the host lacks UI capability
- **THEN** the tool outcome remains successful
- **AND** presentation is `DEGRADED` with artifact/resource references available

### Requirement: Maturity and release evidence remain distinct

The catalog SHALL distinguish implemented local behavior (`PARTIAL` or `SUPPORTED`) from unavailable
platform, official provider, real user-thread, or host UI acceptance. Missing external evidence SHALL prevent
`VERIFIED` and phase release closure.

#### Scenario: Contract passes without official live evidence
- **WHEN** a native provider contract/replay passes but its official live credential gate did not run
- **THEN** the capability is no longer implementation-absent
- **AND** it is not marked `VERIFIED`
