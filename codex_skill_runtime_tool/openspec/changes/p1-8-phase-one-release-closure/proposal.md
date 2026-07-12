## Why

P1.7 closes production plugin materialization and durable asynchronous Hook execution, but strict phase exit
still reports 102 required capabilities below release maturity. Sixty-five blockers have no named automated
test or OpenSpec evidence. Passing the aggregate release suite therefore does not prove the phase-one target.

This change closes the remaining locally executable contracts for targets `P1-01` through `P1-14`, covering
the blocker capability set from `BG-01` through `TLS-11`, while preserving explicit external gates for
official provider credentials, real Codex App and Claude Code user threads, and host UI. Linux/Windows and
wheel-install portability are retained as a future compatibility phase and do not block macOS-first business close.

## What Changes

- Add a capability-ID closure matrix that binds every required P1 blocker to production code, named tests,
  evidence and an external-gate classification.
- Complete core correctness, event/evidence, session, performance, tool and product contracts.
- Complete recorded OpenAI/Anthropic provider, host mode/approval and continuous-session contracts; keep live
  provider and user-thread acceptance separate.
- Complete the frozen MCP protocol inventory and Claude/Codex format and Hook conformance contracts.
- Complete Workflow, child-agent, Team, Goal, Monitor, Channel and Automation recovery contracts.
- Run macOS business, differential, soak, selftest, benchmark and strict phase-exit gates. Retain package and
  portability gates for the future compatibility phase.

## Impact

Additive runtime services and tests, targeted compatibility corrections, capability catalog and generated
views, schema migrations only where durable state is required, release operations documentation and a new
wheel. Security and permission isolation remain deferred under `DEFERRED_SECURITY` and are not silently
treated as phase-one completion.
