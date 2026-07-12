# P1.0-D Transactional State Evidence

## Scope

- Target: `P1-08`
- Capabilities: `STA-01`, `STA-02`, `STA-03`, `STA-04`, `STA-05`, `STA-06`, `STA-07`, `KRN-06`,
  `KRN-07`, `COR-05`, `COR-08`
- Versions: SQLite system binding, schema v1, Python 3.9.6, OpenSpec 1.4.1
- Branch: `feat/universal-runtime-p1`
- Commit: WORKTREE while active

## Baseline

`P1.0-C` archived; `openspec validate --all --strict` exited 0 with 3/3 specs. Unit 36/36,
characterization 2/2, and legacy selftest 57/57 passed with three existing environment skips. Current
`JobRegistry` still performs unlocked whole-file JSON read-modify-write.

## TDD / PDCA

### Cycle 1: Transactional state and legacy import

- `python3 -m unittest discover -s codex-skill-runtime-core/tests/integration -p
  'test_state_migration.py' -v` first failed with `ModuleNotFoundError: runtime.state`.
- Implemented schema v1/WAL, repository, backup/import/export, then observed 3/3 GREEN.
- A failure-injected migration later proved `executescript()` leaked a table before rollback. Replacing it
  with statements inside one explicit transaction made schema and version rollback atomic.
- Backup evidence initially lacked a manifest; RED required source/hash/backup path, then atomic manifest
  generation made migration tests GREEN.

### Cycle 2: Concurrency, leases, and blobs

- Lease/blob tests first failed because modules were absent. Claim races, expiry/reclaim, stale fencing,
  concurrent CAS put, corruption detection, and artifact references were implemented test-first.
- Late heartbeat testing found an expired owner could revive its lease. Heartbeat now requires
  `expires_at > now` in the conditional update.
- Job claim/update/recovery now checks owner/token/expiry in the same write transaction; retryable expired
  jobs queue, unsafe jobs fail, and replacement tokens increase.

### Cycle 3: Original JSON corruption and session dual-write

- Forty concurrent legacy JobRegistry writers reproduced the original failure: the resulting JSON was
  unreadable and `_load()` silently returned zero jobs.
- JobRegistry moved to SQLite; 40/40 jobs and updates remain, integrity is `ok`.
- Twenty sessions each wrote 50 events concurrently with continuous per-session sequence, no crosstalk,
  and idempotent retry producing one row.
- RuntimeSession now writes authoritative session/event/artifact state before legacy JSONL/UI projections.

### Cycle 4: WAL and test isolation

- A reader test under an active writer failed because every transaction reran migration and requested a
  write lock. Successful initialization is now cached under an instance lock; WAL reader test passes.
- Full integration initially failed after isolated success because RuntimeSession test data used the real
  project state root and accumulated blob references. The test now sets a temporary
  `SKILL_RUNTIME_STATE_ROOT`; this fixed isolation rather than weakening ref-count assertions.

### Cycle 5: Twenty-session workload

- Fast profile (3 seconds) passed with 20 sessions split 5/5/4/3/3 across conversation, tool/job/blob, MCP,
  workflow, and pause/resume/cancel; one real child worker was terminated and reclaimed with a newer token.
- Harness was then corrected to inject termination every 600 seconds in release mode. A second fast run
  passed in 3.176 seconds.
- Release command `RUNTIME_SOAK_SECONDS=1800 python3 -m unittest discover -s
  codex-skill-runtime-core/tests/soak -p 'test_twenty_sessions.py' -v` exited 0 in persistent session
  `22561`: `Ran 1 test in 1825.219s`, with three periodic worker terminate/reclaim cycles.

### Cycle 6: Packaging and immutable artifact versions

- First PEP 517 build used setuptools 58 with unsupported PEP 621 metadata, produced
  `UNKNOWN-0.0.0`, and later shell cleanup hid the intermediate failure behind exit 0.
- Moved metadata to setuptools-58-compatible `setup.cfg`, added `set -e`, package schemas, and console
  entry. Clean-venv install then reported version 0.2.0 and resolved packaged schema.
- Final legacy selftest once failed `edit_file`: artifact identity used only session+path, so editing alpha to
  beta looked like one immutable artifact changing digest. A RED integration test reproduced it. Artifact
  IDs now include digest: same content is idempotent, new content is a new ledger version. The next legacy
  selftest returned 57/57.
- Packaging inspection also found strict action schema could not express P1.0-C optional/recovery fields
  under `additionalProperties:false`; a RED schema test was added, schema/prompt were fixed, and unit passed.

## Final Verification

| Command | Exit | Result |
|---|---:|---|
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/integration -v` | 0 | 16 migration/recovery/concurrency tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/soak -p 'test_twenty_sessions.py' -v` | 0 | Final-code fast 20-session fault workload passed in 3.213 seconds. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -v` | 0 | 37 unit tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/characterization -v` | 0 | 2 characterization tests passed. |
| `python3 -m compileall -q codex-skill-runtime-core/runtime codex-skill-runtime-core/tests scripts` | 0 | Compile passed. |
| `python3 scripts/capability_catalog.py validate` | 0 | 158 capabilities valid. |
| `python3 scripts/generate_capability_docs.py --check` | 0 | Generated views current. |
| `openspec validate p1-0-d-sqlite-wal-twenty-sessions --strict` | 0 | Change valid. |
| `python3 scripts/validate_change_evidence.py p1-0-d-sqlite-wal-twenty-sessions` | 0 | Evidence valid. |
| `python3 -B codex_skill_runtime_tool/codex-skill-runtime-core/core_cli.py --runtime-env codex_skill_runtime_tool/config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`; 3 existing environment skips. |
| `RUNTIME_SOAK_SECONDS=1800 python3 -m unittest discover -s codex-skill-runtime-core/tests/soak -p 'test_twenty_sessions.py' -v` | 0 | 1825.219s release soak; 3 kill/reclaims; final integrity/FK/session assertions passed. |
| `python3 -m pip wheel ./codex-skill-runtime-core --no-deps --no-build-isolation --wheel-dir /tmp/universal-runtime-wheel` | 0 | Built `universal_agent_runtime-0.2.0-py3-none-any.whl`; clean venv install/help/version/schema smoke passed. |

Final rebuilt delivery artifact: `dist/universal_agent_runtime-0.2.0-py3-none-any.whl`, SHA-256
`9ecdbd6e9b2293801c24ffcbae9fb277be68254522875b41ff545b745fe1553b`. The first final rebuild command
exited 1 before build because zsh rejected an unmatched `*.egg-info` cleanup glob; cleanup now uses portable
`find -name '*.egg-info' -exec rm`, and the complete `set -e` build/install/smoke command exited 0.

## Maturity Decision

- `STA-01..04` advance to `SUPPORTED` with migration, transaction, lease, recovery, and integration evidence.
- `STA-05..07` advance to `VERIFIED` with concurrent integration plus 30-minute fault soak.
- `KRN-06/07` remain `PARTIAL`: not every future orchestration/channel event and gate has migrated.
- `COR-05` remains `PARTIAL`: event/job idempotency is proven, but every external tool side effect is not.
- `COR-08` remains `MISSING`: deterministic full state replay belongs to later orchestration work.
- `STA-08/09` remain `MISSING`: quotas/backpressure/retention are P1.4.

## Unresolved Gaps

- Legacy session/UI files remain compatibility projections until P1.4 consumers move to repository reads.
- Three environment-dependent legacy tests remain skipped and are not release compatibility evidence.
- The 30-minute soak exceeds the target ledger's minimum; the older plan text mentioning repeated 2-hour
  runs is historical ambition, not silently claimed by this evidence.

## Rollback

Stop writers, run validated legacy export, restore the selected backup manifest, and rename `runtime.db` plus
WAL sidecars. Compatibility files remain throughout this change; no source is silently deleted.
