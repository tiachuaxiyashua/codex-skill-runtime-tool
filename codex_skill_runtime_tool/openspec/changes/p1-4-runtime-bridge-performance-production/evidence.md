# P1.4 Runtime Bridge, Performance, and Production Evidence

## Scope

- Targets: `P1-09`, `P1-10`, `P1-11`, `P1-12`
- Capabilities: `MCP-13`, `MCP-14`, `BG-07`, `STA-08`, `STA-09`, `PER-01` through `PER-09`,
  `PRD-01` through `PRD-12`
- Versions: Codex 0.142.4, Claude Code 2.1.177, MCP 2025-11-25, Python 3.9.6
- Branch: `feat/universal-runtime-p1`
- Commit: WORKTREE while active

## Baseline

P1.3 archived with seven strict OpenSpec items, installable `0.5.0`, explicit suite totals and legacy
`57/57`. Runtime-as-MCP, production context/result policy, retention, doctor and release runner are absent.

## TDD / PDCA

Baseline command `openspec validate p1-4-runtime-bridge-performance-production --strict` exited 0.

### Cycle 1: Runtime bridge and bounded delivery

- RED tests established the eight-tool MCP contract, host/thread correlation, lineage loop/depth rejection,
  question/progress/answer/artifact/result ordering, pagination, cancellation and single-terminal races.
- Added schema v5 bridge persistence, stdio MCP, production and reference backends, Codex/Claude bundles,
  quotas, bounded queues, retention/GC, doctor and an explicit nonzero-discovery release gate.
- A late background completion initially overwrote cancellation. Terminal writes now serialize and ignore all
  late events/artifacts after the first terminal result.

### Cycle 2: Performance policy enters production paths

- Audit found `ContextAssembler` and `ResultCompressor` only in isolated tests and benchmark code. RED tests
  proved a stateless host lost prior-turn semantics and ToolProvider returned the full large payload inline.
- ConversationService now assembles persisted history within the configured model budget when the host lacks
  native conversation state. ToolProviderRegistry now returns a structural summary and preserves the complete
  JSON result as a SHA-256 artifact. These behaviors are verified at their public service/adapter contracts,
  but the supported CLI/MCP composition root still executes through legacy CodexSkillRuntime and does not
  instantiate ConversationService or ToolProviderRegistry. Their maturity therefore remains SUPPORTED/PARTIAL,
  not VERIFIED production-path integration.
- Frozen benchmark passed: repeated context bytes reduced `82.0%`; compression saved `97.1%` with semantic
  golden success; Runtime MCP dispatch p95 was `0.000250 ms`; 1000-event page p95 was `3.698 ms`.

### Cycle 3: Background restart and concurrent owners

- RED restart test proved a prior process could leave a bridge session permanently `RUNNING`. A first recovery
  implementation failed every RUNNING row and a second RED test proved it could terminate another live MCP
  instance's work.
- Pending bridge runs now persist a PID owner marker. Restart reconciliation changes only ownerless/dead-owner
  runs to one `FAILED` result with `runtime_bridge_worker_lost`; a live concurrent owner remains RUNNING and
  can commit SUCCESS. PID reuse remains a documented residual risk.
- This is fail-closed observable recovery, not seamless continuation. A durable worker process/queue is still
  required before background bridge restart can be marked VERIFIED.

### Cycle 4: Deployment-layout diagnosis

- Running legacy selftest with the core directory incorrectly used as standalone root exited 1 with `8/57`
  failures because required external Skill repositories were absent.
- Running the supported `--runtime-env config/skill-runtime.env` contract exited 0 with `57/57`; three
  environment-dependent checks remained explicit SKIP and are not release evidence.

### Cycle 5: Production bridge cancellation

- Review found `CodexSkillRuntimeBackend.cancel()` expected `runtime.cancel_session`, but the production
  CodexSkillRuntime had no such method. Fixture cancellation passed while real bridge cancellation failed.
- RED tests added bridge ID propagation, runtime-aware start, session-scoped process termination and the
  cancel-before-process-registration race. CodexCLI now registers every RuntimeSession, indexes active process
  groups by session, retains early cancellation, and terminates only the matching session. Runtime MCP passes
  bridge identity before backend execution and commits CANCELLED before ignoring any late backend completion.
- The production backend cancellation contract and two CodexCLI cancellation race tests pass. This does not
  provide cross-process task continuation; restart still uses the fail-closed worker-lost policy from Cycle 3.

### Cycle 6: One production composition root

- Review proved the default CLI/MCP facade still launched legacy `codex exec` turns even though host/provider
  services existed. RED contract and integration tests required both entrypoints to construct the same
  `RuntimeComposition`, reuse one native conversation across strict steps and route tool observations through
  `ToolProviderRegistry` plus `ResultCompressor`.
- `HostConversationExecutor` now projects the existing Codex artifact contract over `ConversationService`.
  Codex app-server notification handling merges same-turn `item/completed` agent messages with
  `turn/completed`, preserves all host events, filters interleaved turns, propagates terminal upstream errors,
  uses the configured host timeout and keeps dry-run child env evidence with credential redaction.
- The module-level Runtime MCP server rejects its former legacy production mode; `skill-runtime ... runtime-mcp`
  is the one supported production entrypoint. The module entrypoint remains only for reference protocol smoke.
- Live Codex strict smoke session `20260712-003248-690404-strict-smoke` reached PASS. Its configured proxy
  returned a 502 on the schema turn; the exact upstream error was preserved, JSON fallback and step two reused
  conversation `75f4d3c7-60c2-499e-8041-c4d19a698941`, and `read_file` executed through the registry policy.

### Cycle 7: Durable background execution

- RED restart tests proved v5 had no replayable prompt/context and a daemon thread could not outlive stdio.
  Schema v6 now persists each background start before launch. Production starts a detached `runtime-worker`
  with the same CLI/runtime-env/host arguments; source and installed console entrypoints are both supported.
- Workers claim with a lease and monotonic fencing token, heartbeat while the backend runs, and atomically
  commit all events, artifacts, session status, one terminal result and operation completion. Expired work is
  requeued with the same bridge ID and an observable `worker_attempt`; stale workers cannot partially commit.
- A controller commits cancellation first. The worker heartbeat observes the terminal and invokes cancellation
  in its local backend process; late output cannot replace CANCELLED. Cross-process E2E terminated the stdio
  server after RUNNING and observed SUCCESS, one terminal and attempt 1 directly from SQLite.
- Recovery is intentionally at-least-once for arbitrary external Skill side effects. The bridge ID is the
  idempotency key; the runtime does not claim exactly-once outside its SQLite transaction boundary. Legacy v5
  orphan rows without replay data retain the fail-closed `runtime_bridge_worker_lost` behavior.

### Cycle 8: Terminal projection and portability

- RED entrypoint tests found ordinary Skill summaries retained a running root and chat loop referenced an
  undefined `skill_node`. All non-waiting entrypoints now commit node/session terminal state before writing
  memory/summary; waiting-user remains nonterminal. Ordinary, strict and chat integration tests cover this.
- Legacy isolated-runtime selftest initially lost the dry-run env projection under the host engine. The host
  executor now reuses the established redaction policy; full selftest returned `57/57` with three explicit
  environment skips. Claude live continuity assertions normalize optional terminal punctuation while retaining
  exact session ID, usage and SUCCESS checks.

## Final Verification

| Command | Exit | Result |
|---|---:|---|
| `python3 codex-skill-runtime-core/core_cli.py release-gate` | 0 | Final P1.5 code: 54 unit, 42 contract, 62 integration, 2 characterization, 17 e2e and 5 release tests passed (182 total). |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/differential -v` | 0 | 22 real local Claude 2.1.177/Codex 0.142.4 differential tests passed. |
| `python3 -m unittest discover -s codex-skill-runtime-core/tests/soak -v` | 0 | Fixed 20-session workload with worker recovery passed. |
| `python3 -B codex-skill-runtime-core/core_cli.py --runtime-env config/skill-runtime.env selftest` | 0 | `SELFTEST_SUMMARY total=57 failed=0`; 3 explicit environment skips. |
| `python3 benchmarks/run_runtime_benchmark.py --output test-results/runtime-benchmark.json` | 0 | All frozen latency, context, compression and semantic thresholds passed. |
| `python3 -m compileall -q codex-skill-runtime-core/runtime codex-skill-runtime-core/tests scripts benchmarks` | 0 | Runtime, tests, governance and benchmark modules compile. |
| Claude `plugin validate --strict`, two Skill quick validators, Codex adapter/E2E contract | 0 | Claude bundle and both Skills passed; Codex 0.142.4 has no plugin validate command, so manifest/adapter/MCP E2E are the recorded gates. |
| clean venv install/public imports/doctor/reference MCP/`1.0.0 -> 0.5.0 -> 1.0.0` | 0 | CLI `1.0.0`, schema 6 imports, doctor PASS (6 checks), eight MCP tools, N-1 reinstall verified. |
| `openspec validate --all --strict --no-interactive` | 0 | 8 specs/changes passed. |
| catalog, generated-view and evidence validators | 0 | 158 capabilities valid; generated views current; evidence traceability valid. |

Final wheel: `dist/universal_agent_runtime-1.0.0-py3-none-any.whl`; SHA-256
`6b549811b9aec058cf0db46517f35f0e12c213ed3a703c706a03d45b0e86859c`.

## Unverified Release Gates

- Linux and Windows are defined in GitHub Actions but have no current-run evidence in this worktree.
- Official OpenAI Responses and Anthropic Messages live calls are unverified: no official provider credentials
  were available. A configured third-party OpenAI-compatible proxy is not accepted as official evidence.
- Bundle validators, stdio MCP and Claude fixture dry-run passed, but no real Codex App user-thread or Claude
  Code user-thread plugin invocation E2E was captured.
- Independent core-root legacy selftest is not repository-independent; the supported runtime-env layout passes.
- Arbitrary external Skill side effects remain at-least-once under expired-worker replay; exactly-once requires
  component-level idempotency using the stable bridge session ID.

## Maturity Decision

P1.4 implementation is locally release-candidate quality for trusted content on macOS. Keep the change active
until Linux/Windows, official live-provider and real Codex App/Claude user-thread gates have current evidence;
local implementation completion is not evidence for those external release environments.

## Multi-dimensional Expert Review

Findings, ordered by release impact:

1. Linux/Windows, official OpenAI/Anthropic live provider and real Codex App/Claude user-thread gates have no
   current evidence. CI definitions and local validators do not substitute for those runs.
2. Legacy selftest remains coupled to configured external Skill repositories. Hermetic suites are portable,
   but formal-root and core-only-root legacy outcomes differ.
3. Context/result mechanisms remain duplicated between new services and legacy token-budget/large-result/
   microcompact modules. This raises maintenance cost until the composition-root migration removes one path.
4. Expired-worker replay is at-least-once. The runtime fences state commits but cannot make arbitrary file,
   shell or remote API side effects exactly-once without cooperation from the Skill/tool.

Local trusted-macOS assessment: functionality 9/10, frozen Claude/Codex format compatibility 8.5/10,
interaction/continuity 9/10, execution correctness 9.5/10, 20-session state reliability 9.5/10, performance
9/10, testing/portability 8/10, maintainability/productization 8.5/10. Security and permission isolation are
explicitly deferred by scope and are not scored. Cross-platform production readiness remains unscored until
the external gates above run.

## Rollback

Disable P1.4 services, retain v5/v6 rows, restore the pre-upgrade database backup and install the `0.5.0`
wheel. No P1.0-P1.3 state is deleted.
