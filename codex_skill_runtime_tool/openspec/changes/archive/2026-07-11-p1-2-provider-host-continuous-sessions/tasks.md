## 1. Contract/version freeze
- [x] 1.1 Freeze targets, capabilities, provider/host/session types, error taxonomy and versions.
- [x] 1.2 Freeze ten-turn corpus, 50% repeated-input threshold, migration and rollback.
- [x] 1.3 Validate OpenSpec/evidence.

## 2. Provider core TDD
- [x] 2.1 Write provider contract/capability/error/event tests and observe RED.
- [x] 2.2 Implement provider models, negotiation, event normalization and contract kit to GREEN.
- [x] 2.3 Implement OpenAI Responses adapter test-first; replay/transport are GREEN. Native live release gate is blocked by absent `OPENAI_API_KEY` and remains explicitly unclaimed.
- [x] 2.4 Implement Anthropic Messages adapter test-first; replay/transport are GREEN. Native live release gate is blocked by absent `ANTHROPIC_API_KEY` and remains explicitly unclaimed.

## 3. Host adapters TDD
- [x] 3.1 Write host lifecycle/capability contract tests and observe RED.
- [x] 3.2 Implement standalone host and persistent Codex app-server adapter.
- [x] 3.3 Implement Claude stream-json/session adapter and command differential.

## 4. Continuous sessions TDD
- [x] 4.1 Write snapshot/restart/resume/fork/steer/cancel tests and observe RED.
- [x] 4.2 Implement persistent ConversationService and additive migration.
- [x] 4.3 Run ten-turn corpus and repeated-input benchmark to GREEN.

## 5. Assess/close
- [x] 5.1 Run provider/host/continuity/full/legacy/package/20-session gates.
- [x] 5.2 Record live credential availability, PDCA, gaps, rollback and maturity decisions.
- [x] 5.3 Update catalog/generated views only where acceptance is proven.
- [x] 5.4 Build `v0.4.0-internal`, archive, and validate all specs.
