# Universal Agent Runtime Core：当前实现

本目录保存 Universal Agent Runtime 的现有 Python 实现。它来自旧 Codex Skill Runtime 原型，
当前主要承担 Claude Code 风格组件加载、Codex CLI 子进程编排、runtime tools、session 状态和
兼容性回归。

产品目标与完成状态只以以下文档为准：

- `../docs/UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md`
- `../openspec/project.md`

## 当前架构

```text
Claude-style files
       |
SkillRepositoryLoader
       |
SkillRuntime / StrictActionLoop
       |
ToolExecutor + CodexCLI subprocess
       |
JSON/JSONL session state
```

这是待演进的历史架构，不是最终的厂商中立架构。

## 当前能力状态

| 能力 | 状态 | 说明 |
|---|---|---|
| Claude Skill/command/agent 发现 | PARTIAL | 常见布局和部分 frontmatter 可用，未建立完整版本化合同 |
| Claude plugin/hook | PARTIAL | 覆盖部分 manifest、事件和 handler，不是完整生命周期 |
| MCP | PARTIAL | tools、部分 resources、OAuth/elicitation 可用，缺完整协议与健康管理 |
| Codex 原生格式 | NATIVE_PASS_THROUGH | 子进程可能加载部分 Codex 配置，runtime 尚未统一管理 |
| 连续会话 | EMULATED | 通过 transcript 和 memory 重建，尚未使用持久原生 thread |
| Model Provider | MISSING | 当前只有 Codex CLI 包装，不是模型无关 provider API |
| 并发状态 | MISSING | 共享 JSON 状态尚未满足 20 会话可靠性目标 |
| 执行正确性 | PARTIAL | 尚未完成 fail-open 修复和统一 outcome 状态机 |

## 当前命令

从仓库根目录执行：

```bash
python3 -B codex_skill_runtime_tool/codex-skill-runtime-core/core_cli.py \
  --runtime-env codex_skill_runtime_tool/config/skill-runtime.env inspect
```

运行一个已发现的 Skill：

```bash
python3 -B codex_skill_runtime_tool/codex-skill-runtime-core/core_cli.py \
  --runtime-env codex_skill_runtime_tool/config/skill-runtime.env \
  run /<namespace>:<skill> "<arguments>"
```

运行现有回归测试：

```bash
python3 -B codex_skill_runtime_tool/codex-skill-runtime-core/core_cli.py \
  --runtime-env codex_skill_runtime_tool/config/skill-runtime.env selftest
```

回归测试通过只证明已覆盖合同没有回退。存在必测 `SKIP`、缺少 live integration 或未满足目标
账本门槛时，不得据此宣称相应路线图目标完成。

## 状态目录

现有实现使用：

```text
codex_skill_runtime_tool/.skill-runtime/
```

其中包括隔离的 Codex home、session、job、memory、plugin 和 UI process 状态。该布局会在
`P1-08` 中迁移到事务状态存储；新代码不得增加新的共享 JSON read-modify-write 状态源。

## 历史资料

旧的兼容审计、参考工程对照和验证报告已移入：

`../docs/history/pre-universal-runtime/`

这些资料不再定义当前支持状态。
