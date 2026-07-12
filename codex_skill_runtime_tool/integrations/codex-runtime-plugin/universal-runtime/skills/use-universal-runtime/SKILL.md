---
name: use-universal-runtime
description: Delegate Claude Code, Codex, or mixed-format skills and plugins to Universal Agent Runtime through MCP. Use when Codex discovers a requested component that cannot run completely in the current host, when a user explicitly asks to use Universal Runtime, or when an existing runtime session must be continued, answered, cancelled, or inspected.
---

# Use Universal Runtime

Call `runtime_discover` and `runtime_compatibility` before delegation. Preserve all Claude and Codex
declarations in mixed components; do not choose one vendor format and discard the other.

Start with `runtime_start`, passing host `codex`, the current thread identifier, and routing lineage.
Poll `runtime_events` with its cursor. Surface questions to the user, call `runtime_answer`, and continue
polling until one terminal result arrives. Use `runtime_cancel` only for a nonterminal session. Return
artifact references from `runtime_artifacts` without embedding large file contents.

Never delegate when the lineage already includes the runtime ID or would exceed its maximum depth.
