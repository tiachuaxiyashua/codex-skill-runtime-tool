# Universal Agent Runtime

本目录正在从 Codex Skill Runtime 原型演进为厂商中立、模型无关的 Universal Agent Runtime。

## 当前状态

当前代码已经具备 Claude Code 风格 Skill、command、agent、plugin、hook、MCP、工具循环、
会话记录、memory、CLI 和 Web UI 等原型能力，但仍有以下关键限制：

- 执行后端主要是反复启动 `codex exec`，尚未形成模型无关 provider 层。
- Claude Code 与 Codex 格式均未达到完整、版本化的兼容合同。
- Codex app-server 和 Claude Code 原生连续会话尚未接入。
- 工具失败仍存在 fail-open 风险。
- 共享 JSON 状态不满足 20 会话并发可靠性目标。
- 当前只适用于运行内容可信的本机或受控环境。

因此，当前版本不得描述为完整兼容任意 Skill 或生产级通用运行器。

## 当前规范

- 目标、分期与验收账本：`docs/UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md`
- 三期工程实施方案：`docs/UNIVERSAL_AGENT_RUNTIME_IMPLEMENTATION_PLAN_CN.md`
- 开发规则：`openspec/project.md`
- 当前文档索引：`docs/README.md`
- 完整能力矩阵页面：`../claude-codex-mechanism-map.html`
- 历史资料：`docs/history/` 和 `openspec/changes/archive/`

历史资料不定义当前能力状态，不参与路线图勾选或发布判断。

## 当前入口

检查 runtime：

```bash
python3 -B codex_skill_runtime_tool/codex-skill-runtime-core/core_cli.py \
  --runtime-env codex_skill_runtime_tool/config/skill-runtime.env inspect
```

运行现有回归测试：

```bash
python3 -B codex_skill_runtime_tool/codex-skill-runtime-core/core_cli.py \
  --runtime-env codex_skill_runtime_tool/config/skill-runtime.env selftest
```

启动现有 Web UI：

```bash
python3 -B codex_skill_runtime_tool/runtime-ui.py \
  --runtime-env codex_skill_runtime_tool/config/skill-runtime.env --port 8765
```

这些命令描述当前遗留实现，不代表目标架构已经完成。
