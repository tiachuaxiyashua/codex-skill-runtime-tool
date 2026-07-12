# P1.0-B Runtime IR And Adapter Ports Evidence

## Scope

- Target: `P1-01`
- Capabilities: `KRN-01`, `KRN-02`, `KRN-03`, `KRN-04`, `KRN-08`
- Branch: `feat/universal-runtime-p1`
- Versions: Runtime IR `runtime-ir/v1`, Python 3.9.6, OpenSpec 1.4.1
- Commit: WORKTREE while active

## Plan Baseline

`P1.0-A` archived with catalog and generation checks at exit 0, OpenSpec strict 1/1, and legacy
`SELFTEST_SUMMARY total=57 failed=0`. The three documented environment-dependent tests remained skipped.

## TDD / PDCA Log

### Cycle 1: Test bootstrap and missing modules

- Plan: write all IR, merge, adapter, registry, and architecture tests before production packages.
- Do: the first `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -p 'test_ir_*.py' -v`
  failed because the repository-root command did not expose the uninstalled core package.
- Check: after adding a test-only core-root bootstrap, tests failed specifically with
  `ModuleNotFoundError: runtime.ir` and `runtime.adapters`; architecture failed because `runtime/ir` was
  absent. These are the intended RED conditions.
- Act: implemented only the APIs exercised by those tests.

### Cycle 2: Source deduplication

- Check: first merge GREEN attempt failed with `TypeError: unhashable type: 'dict'` while deduplicating
  frozen `ComponentSource` objects whose extension maps are intentionally mutable JSON values.
- Root cause: frozen dataclasses are not hashable when any field is unhashable.
- Act: deduplicate sources by their complete canonical sort key, which includes canonical extension JSON.

### Cycle 3: Collection representation and default values

- Check: canonical union initially returned tuples inside JSON-compatible `attributes`; a follow-up RED
  test also proved top-level tuple fields were converted to lists. Empty/default scalar placeholders such as
  `version=""` and `install_state="unknown"` produced false conflicts with explicit declarations.
- Root cause: recursive JSON merge lacked dataclass-field type/default context.
- Act: nested arrays remain canonical JSON lists; top-level tuple fields are restored from dataclass
  metadata; a default is ignored when another declaration supplies a non-default value. Six merge tests and
  five round-trip tests then passed.

### Cycle 4: Generated view command

- Check: `python3 scripts/generate_capability_docs.py generate` exited 2 because the generator has no
  subcommand.
- Root cause: the CLI uses no argument for write mode and `--check` for drift mode.
- Act: reran `python3 scripts/generate_capability_docs.py` followed by
  `python3 scripts/generate_capability_docs.py --check`; generation and drift check exited 0.

## Final Verification

| Command | Exit | Result |
|---|---:|---|
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -p 'test_ir_*.py' -v` | 0 | 11 IR round-trip/merge tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -p 'test_adapter_ports.py' -v` | 0 | 3 port/registry tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -p 'test_architecture_dependencies.py' -v` | 0 | Vendor-import boundary passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -v` | 0 | All 29 unit tests passed. |
| `python3 -m compileall -q codex-skill-runtime-core/runtime codex-skill-runtime-core/tests/unit scripts` | 0 | Runtime, tests, and scripts compile. |
| `python3 scripts/capability_catalog.py validate` | 0 | 158 capabilities valid. |
| `python3 scripts/generate_capability_docs.py --check` | 0 | Generated views current. |
| `python3 scripts/validate_change_evidence.py p1-0-b-runtime-ir-adapter-ports` | 0 | Change evidence valid. |
| `openspec validate p1-0-b-runtime-ir-adapter-ports --strict` | 0 | Change valid. |
| `python3 -B codex_skill_runtime_tool/codex-skill-runtime-core/core_cli.py --runtime-env codex_skill_runtime_tool/config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`; 3 existing environment skips. |

## Maturity Decision

`KRN-01`, `KRN-02`, `KRN-03`, `KRN-04`, and `KRN-08` advance to `SUPPORTED` with unit and OpenSpec
evidence. They do not advance to `VERIFIED`: Claude/Codex format differential tests, execution-planner
integration, and 20-session soak belong to later work packages.

## Unresolved Gaps

- These types are not yet wired into legacy public CLI/API/UI paths.
- Format adapters and real vendor fixtures are P1.1 work; provider, host, and tool implementations are later.
- `ExecutionOutcomeSpec` is a declaration slot only; fail-closed reduction is P1.0-C.
- Runtime events and durable records are schema slots only; persistence and replay are P1.0-D.
- The legacy external-layout, live-strict, and live-Codex-QA tests remain skipped and are not used to claim
  format or host verification for this change.

## Rollback

Remove the additive `runtime/ir`, `runtime/adapters`, and `runtime/catalog` modules and their new tests. No
legacy state, user Skill repository, public CLI, or persisted schema is changed by this work package.
