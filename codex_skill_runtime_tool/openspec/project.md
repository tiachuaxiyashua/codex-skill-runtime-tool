# Project: Universal Agent Runtime

## Source Of Truth

当前产品目标、阶段范围、能力状态、完成定义和验收账本统一维护在：

`docs/UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md`

历史 OpenSpec change 已移入 `openspec/changes/archive/`。历史 change 只保留设计和验证证据，
不再定义当前产品范围，也不得作为路线图 checkbox 或发布状态的完成依据。

## Purpose

构建厂商中立、模型无关、宿主可嵌入、格式可组合的 Agent Runtime。Runtime 将 Claude
Code、Codex 以及后续厂商的公开 Skill、Agent、Plugin、Hook、MCP 声明编译为统一组件图，
并通过可插拔的 format adapter、model provider、host adapter 和 tool provider 执行。

同一个组件可以混合多种厂商声明。互补能力合并，不可合并的冲突必须产生诊断，不按厂商
互斥，也不静默忽略未知字段。

## Governing Development Rules

- 每个新 change 必须引用一个或多个 `P1-*`、`P2-*` 或 `P3-*` 目标编号，并引用一个或多个
  稳定能力 ID（例如 `ORC-03`、`MCP-09`）。`P1.0` 治理 change 完成前，ID 来自
  `../../claude-codex-mechanism-map.html`；完成后只允许引用 `../capabilities/catalog.yaml`。
- `P1.0` 完成后，`../capabilities/catalog.yaml` 是能力状态、版本、稳定性、阶段和证据的唯一
  事实源；`../../claude-codex-mechanism-map.html` 和目标账本摘要必须由 catalog 生成或校验，
  不得手工漂移。
- 外部格式、宿主或 provider 新增公开能力时，先更新能力 inventory、必要性和阶段归属，再实现；
  不得因为现有表中没有条目而静默忽略。
- 每个 change 必须说明冻结的 provider、host 和 format 版本，以及迁移影响和回滚方法。
- 每个外部能力必须标记 `STABLE / EXPERIMENTAL / OBSERVED / RUNTIME_EXTENSION`，实验能力不得
  作为稳定兼容承诺，除非同时提供稳定 fallback。
- 格式解析、模型调用、宿主集成和工具执行通过独立 adapter 进入统一 Runtime IR。
- 新厂商适配不得把 provider-specific 分支散布到 execution kernel。
- `NATIVE_PASS_THROUGH`、prompt 约定、工具别名或“可以配置”不等于 `SUPPORTED`。
- 已配置但握手失败的外部能力必须显示为不可用，不能显示为已支持。
- 工具或必需步骤失败时不得因为模型文字声称成功而 PASS。
- Gate 只消费结构化 `ExecutionOutcome` 和可验证证据。
- 使用 PDAC 和 TDD：Plan 冻结合同；Do 先观察失败测试；Assess 运行完整适用矩阵；Close
  写入 evidence 并更新目标账本。
- 路线图 checkbox 只有满足目标账本第 4.2 节全部门槛才可勾选。
- 必测项目存在 `SKIP`、缺少真实集成证据或仍有未声明降级时，目标保持未完成。
- 文档、CLI、API 和 UI 使用同一 capability 状态和版本术语。
- 能力成熟度和执行结果使用两套独立状态机；禁止用一次成功执行把能力标记为 `SUPPORTED`。
- `Workflow`、`Team`、`Goal`、`Monitor`、`Channel` 和 `Automation` 必须有可执行、可恢复的
  状态合同；只写状态文件或依赖 prompt 约定不得标记为支持。
- 项目文件使用仓库相对路径，不写入机器特定的项目绝对根路径。

## Current Constraints

- 当前实现仍主要通过 Codex CLI 子进程执行，这是待替换的历史实现，不是长期架构约束。
- 现有 Skill、Agent、Plugin 和 Hook 兼容行为必须保留为回归基线，但不自动视为已达到目标。
- 安全与权限隔离暂不作为第一、二期完成门槛；发布声明必须限定为可信内容环境。
- 不复制厂商私有源码、隐藏 system prompt、私有推理或内部存储实现。
- 不为完成新路线而删除现有安全检查。

## Change Layout

新的 change 使用：

```text
openspec/changes/<target-id>-<name>/
  proposal.md
  design.md
  tasks.md
  evidence.md
```

历史资料只允许放在：

```text
openspec/changes/archive/
docs/history/
```
