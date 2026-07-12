# P1.0 Capability Governance Evidence

## Scope

- Targets: `P1-01`, `P1-11`, `P1-12`
- Capability ranges: all 158 migration IDs; governance primarily covers `KRN-*` and `PRD-*`
- Branch: `feat/universal-runtime-p1`
- Baseline versions: Claude Code 2.1.177, Codex CLI 0.142.4, Python 3, OpenSpec 1.4.1

## Plan Baseline

Before implementation:

- `python3 -m compileall -q ...` exited 0.
- Runtime selftest reported `SELFTEST_SUMMARY total=57 failed=0`.
- Three environment-dependent tests were skipped: external layout, live strict, and live Codex QA.
- `openspec list` reported no active changes before this change was created.

## PDCA Log

### Cycle 1: Catalog governance

- Plan: freeze schema, 158-ID migration, version profiles, generation, and evidence contracts.
- Do: added catalog tests before implementation; initial run produced 5 expected missing-module errors.
- Check: migration initially produced 157 entries instead of 158.
- Act: added a regression test for a final `C(...)` entry without a trailing comma, fixed the parser,
  and verified all 158 IDs migrate uniquely.

### Cycle 2: Generated views

- Plan: generate HTML data, ledger summary, and version profile files deterministically.
- Do: added generation tests before the generator; initial run produced 4 expected missing-module errors.
- Check: generate followed by `--check` detected immediate ledger drift because summary markers were nested.
- Act: made marker ownership singular and added artifact-path context to drift diagnostics; generation became idempotent.

### Cycle 3: OpenSpec evidence gate

- Plan: reject changes without target IDs, capability IDs, versions, commands, exit codes, or commit identity.
- Do: added 4 tests before implementation; initial run failed because the validator did not exist.
- Check: all required failure cases were observed.
- Act: implemented active-change validation; all 4 tests pass.

## Final Verification

Assessment commands and final results are recorded below. Commit: WORKTREE while this active change is
being assessed; the archive evidence records the closing commit.

OpenSpec commands are run from `codex_skill_runtime_tool/`; repository-level Python commands are run from
the repository root. This prevents a valid change from being reported as unknown because the CLI resolved
the wrong `openspec/` directory.

| Command | Exit | Result |
|---|---:|---|
| `python3 codex_skill_runtime_tool/scripts/capability_catalog.py validate` | 0 | Catalog valid; 158 capabilities. |
| `python3 codex_skill_runtime_tool/scripts/generate_capability_docs.py --check` | 0 | Generated HTML and ledger views are current. |
| `python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/unit -p 'test_capability_*.py' -v` | 0 | 10 tests passed. |
| `python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/unit -p 'test_change_evidence.py' -v` | 0 | 4 tests passed. |
| `python3 codex_skill_runtime_tool/scripts/validate_change_evidence.py p1-0-capability-governance` | 0 | Change traceability and evidence valid. |
| `openspec validate p1-0-capability-governance --strict` | 0 | Change valid; run from `codex_skill_runtime_tool/`. |
| `python3 -m compileall -q codex_skill_runtime_tool/codex-skill-runtime-core/runtime codex_skill_runtime_tool/scripts` | 0 | Runtime and governance scripts compile. |
| `node /tmp/capability-page-smoke.cjs http://127.0.0.1:48761/claude-codex-mechanism-map.html` | 0 | Chromium desktop/mobile smoke passed. |
| `python3 -B codex_skill_runtime_tool/codex-skill-runtime-core/core_cli.py --runtime-env codex_skill_runtime_tool/config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`. |

Browser plugin was not available, so the documented Playwright fallback used Chromium 1.61.0. Both
1440x1000 and 390x844 viewports rendered all 158 rows, returned one `KRN-07` search match, exposed the
empty state, filtered the security phase to 3 rows, and emitted zero console errors. In both viewports the
document scroll width equaled its client width; only the capability table's own wrapper scrolled
horizontally. The page contains four associated filter labels, one table caption, and eight scoped column
headers. Screenshots were inspected at `/tmp/capability-page-desktop.png` and
`/tmp/capability-page-mobile.png`; temporary QA artifacts are intentionally not committed.

The legacy selftest has three expected environment-dependent skips: external layout fixtures were not
downloaded, and no live strict or live Codex QA target was supplied. These skips mean the baseline still
does not prove full compatibility or production readiness. This governance-only change does not mark any
runtime behavior as `SUPPORTED` or `VERIFIED`, and therefore does not check off later phase-one target
requirements in the target ledger.

## PDCA Assessment

- Check: the first evidence command failed because proposal ranges such as `KRN-*` were not concrete IDs;
  the first OpenSpec command failed because it ran from the repository root rather than the OpenSpec root.
- Root cause: the validator intentionally accepts only stable concrete IDs, while OpenSpec discovers its
  project relative to the working directory.
- Act: proposal traceability now names `KRN-07` and `PRD-11`, and evidence records the command working
  directory. Both gates subsequently exited 0.
- Check: initial PTY selftest collection returned before the child process completed and provided no usable
  output.
- Root cause: command-session output collection detached while the Python process was still running; the
  runtime test itself did not fail.
- Act: final verification uses an unbuffered process in a persistent command session and polls that same
  session to its explicit exit code. The complete output records 57 results and zero failures.

## Unresolved Gaps

- The three legacy environment-dependent tests remain skipped and are not release evidence for P1.1-P1.4.
- Catalog entries retain their migrated maturity; this change establishes governance, not behavior parity.
- Security work remains explicitly deferred to the separate security phase and was not removed.

## Rollback

Remove governance/generated files and restore pre-change HTML/ledger generated blocks. Runtime session state and
user Skill repositories are not modified by this change. The generated blocks can be restored by reverting
this change; no database or session migration is required.
