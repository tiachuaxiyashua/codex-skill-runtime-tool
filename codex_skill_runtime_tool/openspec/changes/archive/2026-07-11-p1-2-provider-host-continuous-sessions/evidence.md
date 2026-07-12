# P1.2 Provider, Host, and Continuous Session Evidence

## Scope

- Targets: `P1-05`, `P1-06`
- Capabilities: `PRV-01` through `PRV-12`, `HST-01` through `HST-05`, `HST-08` through `HST-10`,
  `SES-01` through `SES-09`, `SES-12`
- Versions: Codex 0.142.4, Claude Code 2.1.177, OpenAI Responses v1 wire contract, Anthropic
  Messages 2023-06-01 wire contract, Python 3.9.6
- Branch: `feat/universal-runtime-p1`
- Commit: WORKTREE while active

## Baseline

P1.1 archived with five OpenSpec specs passing, format differential 20/20, mixed contract 4/4, unit 39/39,
integration 16/16, characterization 2/2, legacy selftest 57/57, and installable `0.3.0`. Legacy model turns
still start `codex exec`; provider/host ports do not express stream, usage, cancellation or native identity.

## TDD / PDCA

Baseline command `openspec validate p1-2-provider-host-continuous-sessions --strict` exited 0.

### Cycle 1: Provider contracts

- Contract tests first failed because `runtime.adapters.providers` did not exist. Added capability
  negotiation, normalized events/results/usage/tools, error taxonomy, structured-output validation,
  cancellation and duplicate tool ID rejection.
- OpenAI terminal events initially produced a nested `(usage, completed)` tuple; the reducer failed before
  terminal detection. Event flattening made the OpenAI and Anthropic replay adapters GREEN.
- Standard-library SSE transport was implemented test-first with HTTP classification, Retry-After,
  idempotent body replay and pre-connection/per-frame cancellation.

### Cycle 2: Host and conversation lifecycle

- Host tests first failed because the package was absent. Added Codex JSON-RPC, Claude stream-json and
  standalone provider hosts with explicit unsupported operations.
- Conversation tests first failed because no persistent service or schema v2 existed. Added transactional
  v2 migration, immutable snapshots, native IDs, ten-turn incremental turns, restart/resume, fork, stale
  steer and single-terminal cancel.
- Full integration caught that the v2 migration removed P1.0's injectable `MIGRATION_1` rollback boundary;
  the compatibility injection point was restored and all old migration tests returned GREEN.
- Request accounting initially self-reported zero repetition. It now stores host-reported wire bytes, and
  selected-turn fork requires `fork_at`; Codex uses fork plus rollback while unsupported hosts fail clearly.

### Cycle 3: Real Codex and Claude differential

- Codex `thread/start` followed immediately by resume failed with `no rollout found`; a thread is durable
  only after a turn. The real test now completes one minimal turn, then resume/fork/delete, and passes.
- Claude stream-json first failed because `--verbose` is required. The command contract was corrected.
- Default Claude startup loaded large project/plugin context. Runtime host smoke now uses `--safe-mode` and
  an empty tool set while preserving local OAuth. First turn uses `--session-id`; later turns use `--resume`.
- A live continuity run in plan mode produced a plan instead of literal output. Normal corpus uses
  `dontAsk`; plan-mode persistence remains a separate command contract. Two live turns preserve one native
  session ID and return the requested results.

## Credential Gate

Credential presence check reports `OPENAI_API_KEY=false` and `ANTHROPIC_API_KEY=false`. OpenAI/Anthropic
record/replay and transport contracts pass, but native API live smokes are not claimed. Claude Code OAuth
and Codex configured-provider host smokes do not substitute for those API keys.

## Final Verification

| Command | Exit | Result |
|---|---:|---|
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/contract/providers -v` | 0 | 12 provider/SSE/retry/cancel contracts passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/contract/hosts -v` | 0 | 8 host/JSON-RPC contracts passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/integration/hosts -v` | 0 | 6 migration/continuity/fork/steer/cancel tests passed. |
| `python3 -m unittest codex-skill-runtime-core/tests/differential/test_codex_host_lifecycle.py -v` | 0 | Real Codex start/turn/resume/fork/delete passed. |
| `python3 -m unittest codex-skill-runtime-core/tests/differential/test_claude_host_continuity.py -v` | 0 | Real Claude two-turn resume passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -v` | 0 | 39 unit tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/integration -v` | 0 | 16 P1.0 integration regressions passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/unit -v` | 0 | 39 unit tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/contract -v` | 0 | 32 contracts passed after cumulative P1.3 additions. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/integration -v` | 0 | 33 integration tests passed after cumulative P1.3 additions. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/differential -v` | 0 | 22 differential tests passed, including real Codex and Claude lifecycle. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/characterization -v` | 0 | 2 fail-closed probes passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/soak -v` | 0 | Fixed 20-session workload passed. |
| `python3 -B codex-skill-runtime-core/core_cli.py --runtime-env config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`; 3 environment-dependent skips remain non-release evidence. |
| credential presence check | 0 | `OPENAI_API_KEY=false`, `ANTHROPIC_API_KEY=false`; native provider live gates not run or claimed. |
| clean venv install/`--version`/public adapter import smoke | 0 | Installed `universal-agent-runtime 0.4.0`; provider, host, and conversation public imports resolved. |

## Maturity Decision

- `PRV-01`, `PRV-05`, `PRV-07`, `PRV-11`, `HST-01`, `HST-02`, `SES-01`, `SES-02`, `SES-03`,
  `SES-04`, `SES-07`, and `SES-08` have direct contract/integration or live-host evidence.
- `PRV-02/03` cannot satisfy their catalog live-smoke acceptance without native API credentials and remain
  below VERIFIED. Provider routing/fallback and every host-native advanced surface remain later work.

## Rollback

Disable additive provider/host/conversation services and retain legacy facades and P1.1 format compilation.

Delivery artifact: `dist/universal_agent_runtime-0.4.0-py3-none-any.whl`, SHA-256
`1878251b857667d6cc6a5def4c1a6d41d1bdbba4ab8d5b29b029153562566bbc`.
