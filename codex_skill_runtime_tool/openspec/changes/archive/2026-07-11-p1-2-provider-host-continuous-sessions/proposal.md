## Why

The legacy runtime starts a new `codex exec` for many steps, has no native OpenAI/Anthropic provider
contract, and cannot preserve one permission/component/provider snapshot across start, resume, fork, steer,
cancel, and process restart. This prevents natural Claude Code-style continuity and future provider reuse.

This change implements targets `P1-05` and `P1-06`, primarily `PRV-01` through `PRV-12`, `HST-01`
through `HST-05`, `HST-08` through `HST-10`, and `SES-01` through `SES-09` and `SES-12`.

## What Changes

- Add a versioned provider request/event/result/error contract with capability negotiation.
- Add native OpenAI Responses and Anthropic Messages adapters with injectable HTTP transports, stream,
  tool, structured output, multimodal references, usage, cancellation, retry classification, and replay.
- Add Codex app-server, Claude Code stream-json, and standalone host adapters.
- Add a persistent conversation service for start/turn/resume/fork/steer/interrupt/cancel/restart.
- Preserve provider/host IDs, component/tool/policy/mode snapshots and pending work in SQLite.
- Add a fixed ten-turn continuity corpus and repeated-input/token accounting benchmark.

## Impact

- New `runtime/adapters/providers/`, `runtime/adapters/hosts/`, and `runtime/services/conversations.py`.
- New provider/host contract and continuity integration tests.
- Additive migration only; legacy CLI/session facades remain available until P1.4.
