# Archived OpenSpec Changes

本目录保存 Universal Agent Runtime 目标建立前的已完成、已取代或停止维护的 change。

- archive 中的任务勾选只表示旧 change 当时的局部任务状态。
- archive 中的 spec delta 不会自动成为当前产品规范。
- archive 中的 evidence 只用于历史追溯。
- 当前 change 必须从 `P1-*`、`P2-*` 或 `P3-*` 目标编号开始，并建立在
  `docs/UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md` 上。

`2026-07-11-runtime-reference-mechanism-completion` 的最后一项“commit and push”未完成，但其
实现内容已被后续 change 和当前目标账本吸收，因此作为 superseded change 归档，而不是继续
留在活跃队列。

## Archive Manifest

| Change | 归档状态 | 当前处理 |
|---|---|---|
| `2026-07-11-codex-runtime-equivalence` | completed, superseded | 旧 CCGS/Codex 等价目标被厂商中立目标取代 |
| `2026-07-11-runtime-architecture-facts-check` | completed, superseded | 历史架构事实保留为证据，当前基线以目标账本为准 |
| `2026-07-11-runtime-conversational-agent-loop` | completed, regression-only | 现有聊天循环保留为回归，不代表原生连续会话完成 |
| `2026-07-11-runtime-long-context-memory` | completed, regression-only | 现有 memory/compact 保留为回归，不代表 token 目标完成 |
| `2026-07-11-runtime-reference-mechanism-completion` | stopped, superseded | 8/9 任务；未完成项不再恢复，能力由新路线重新验收 |
| `2026-07-11-runtime-reference-tool-gap-closure` | completed, regression-only | 工具覆盖保留为回归，不代表格式或宿主完整兼容 |
| `2026-07-11-runtime-skill-tool-coverage-completion` | completed, regression-only | action/schema 覆盖保留为回归，不代表工具执行语义完整 |
| `2026-07-11-runtime-ui-config-boundary-refactor` | completed, regression-only | 配置边界保留；UI 和状态模型仍属现有实现 |

`regression-only` 表示相关测试仍应保持通过，但不会自动满足任何 `P1-*` 目标。
