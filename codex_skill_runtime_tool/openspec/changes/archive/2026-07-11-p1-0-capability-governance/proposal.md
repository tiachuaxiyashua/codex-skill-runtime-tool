## Why

The current capability inventory is embedded in HTML while phase summaries and status terminology are
maintained separately in Markdown. This has already produced path, status, roadmap, and vendor-format
drift, so implementation cannot use the inventory as a reliable release contract.

This change establishes the governance prerequisite for phase one before runtime behavior is refactored.
It covers targets `P1-01`, `P1-11`, and `P1-12`, and the existing capability ranges `KRN-*`, `FMT-*`,
`HOK-*`, `MCP-*`, `PRV-*`, `HST-*`, `SES-*`, `ORC-*`, `BG-*`, `TLS-*`, `COR-*`, `STA-*`, `PER-*`,
`PRD-*`, and `SEC-*`. The directly governed catalog capabilities are `KRN-07` (artifact and evidence
ledger) and `PRD-11` (durable development rules); range notation describes migration coverage and does
not replace concrete capability traceability.

## What Changes

- Add a versioned, machine-readable capability catalog and JSON Schema.
- Migrate all 158 existing capability IDs without renumbering them.
- Record capability kind, vendor, surface, specification version, stability, requirement class,
  milestone, targets, dependencies, maturity, execution modes, tests, evidence, and verification date.
- Add frozen evidence profiles for Claude Code 2.1.177, Codex 0.142.4 stable and experimental schemas,
  and MCP 2025-03-26 and 2025-11-25.
- Add catalog validation and deterministic documentation generation/check commands.
- Correct the Codex Skill interface contract from `SKILL.json` to `agents/openai.yaml`.
- Make capability maturity distinct from execution outcomes.
- Add a change-evidence validator so later OpenSpec changes cannot claim capabilities without IDs and evidence.

## Capabilities

### New Capabilities

- `capability-governance`: Defines the canonical catalog, version evidence, generation, validation,
  migration, and OpenSpec traceability contracts.

### Modified Capabilities

None. There are no active current-generation OpenSpec specs; archived specs remain historical evidence.

## Impact

- New files under `capabilities/`, `scripts/`, and the standard test tree.
- Generated data in `claude-codex-mechanism-map.html` and summary data in the target ledger.
- `openspec/project.md` switches to catalog IDs after this change closes.
- No runtime execution behavior, persisted session data, provider calls, or public CLI behavior changes.
