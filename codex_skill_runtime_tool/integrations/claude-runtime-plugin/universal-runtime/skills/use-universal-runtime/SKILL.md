---
name: use-universal-runtime
description: Delegate Claude Code, Codex, or mixed-format skills and plugins to Universal Agent Runtime through MCP. Use when Claude Code cannot completely execute a requested external component, when a user explicitly asks to use Universal Runtime, or when a runtime session must be continued, answered, cancelled, or inspected.
---

# Use Universal Runtime

Call `runtime_discover` and `runtime_compatibility` before delegation. Preserve complementary Claude and
Codex declarations in mixed components.

Start with `runtime_start`, passing host `claude`, the current session identifier, and routing lineage.
Poll `runtime_events` from the returned cursor. Ask any runtime question in the current conversation, call
`runtime_answer`, then continue polling until one terminal result arrives. Return artifact references through
`runtime_artifacts`. Do not delegate when lineage already contains the runtime ID.
