## Context

The inventory currently lives as JavaScript calls in a standalone HTML file. The target ledger manually
duplicates counts, status names, and phase mappings. Phase-one implementation needs stable IDs and version
evidence before it can safely update capability maturity.

## Goals / Non-Goals

**Goals:**

- Create a portable standard-library catalog tool.
- Preserve all existing IDs while correcting verified factual errors.
- Make generated artifacts reproducible and reviewable.
- Validate future OpenSpec references and evidence.

**Non-Goals:**

- Implement Runtime IR, SQLite, providers, hosts, MCP execution, or orchestration.
- Mark any currently missing capability as supported.
- Fetch remote documentation during normal validation.
- Rewrite archived OpenSpec evidence.

## Decisions

### JSON-compatible YAML

`catalog.yaml` and version profiles use JSON syntax, which is valid YAML 1.2. The runtime tool parses them
with Python's standard `json` module so clean installations do not require PyYAML before dependency setup.

### Catalog owns data; templates own presentation

The catalog contains structured capability facts. `generate_capability_docs.py` injects a deterministic JSON
payload between marker comments in the HTML and a deterministic summary block in the target ledger.
Presentation HTML and prose outside those markers remain hand-maintained.

### Explicit version profiles

Capabilities reference profile IDs rather than embedding ad hoc version strings. Profiles record the source
kind, stability, local evidence command/path, and last verification date. Remote URLs are supporting links,
not the only evidence.

### Transitional migration check

The first migration parser reads the current `C(...)` inventory and compares its ID/name/domain/contract
fields with the catalog. After migration closes, the catalog generates the payload and the legacy parser is
retained only as a regression fixture.

## Error Handling

- Validation accumulates all deterministic errors and exits 1.
- Parse errors include file and field context without dumping secrets.
- Unknown schema fields are rejected in governance files to prevent misspelled metadata.
- Missing evidence files keep a capability below `VERIFIED` and fail release validation when required.

## Migration And Rollback

Migration adds governance files and generated blocks only. Rollback removes these files and restores the
pre-change generated blocks; runtime state is unaffected. Existing IDs are never renumbered.

## Test Strategy

- Unit tests: schema/enums, duplicates, dependencies, stability/maturity invariants.
- Golden tests: deterministic catalog serialization and generated payload.
- Migration test: exact set of 158 IDs and key legacy fields.
- Integration test: OpenSpec change/evidence validation and documentation `--check`.
- Browser smoke: page loads 158 entries, filters work, and accessibility semantics remain present.
