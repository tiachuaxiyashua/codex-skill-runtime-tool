# Universal Agent Runtime 目标、路线图与验收账本

> 状态：目标基线 v3
> 建立日期：2026-07-11
> 适用目录：`codex_skill_runtime_tool/`
> 推进方法：PDAC（Plan -> Do -> Assess -> Close）

## 1. 文档用途

本文档是 Universal Agent Runtime 后续开发的目标合同、分期路线图和验收账本。
后续需求、设计、实现、测试和复评都必须引用本文档中的目标编号，不以“代码已经存在”或
“selftest 通过”代替完成判断。

本文档同时回答五个问题：

1. 最终产品是什么。
2. 当前已经具备什么，成熟度如何。
3. 各阶段还需要补什么。
4. 每项能力怎样实现才算完成。
5. 使用什么测试和证据验收，何时允许勾选完成。

## 2. 产品目标

构建一个**厂商中立、模型无关、宿主可嵌入、格式可组合**的 Agent Runtime：

- 可以使用 OpenAI、Anthropic、DeepSeek、GLM 以及后续厂商的原生模型 API。
- 可以加载 Claude Code、Codex 以及后续厂商的 Skill、Agent、Plugin、Hook、MCP
  等公开格式。
- 同一个组件可以同时包含多种厂商声明；runtime 合并能力，不强制归类为 Claude 组件或
  Codex 组件。
- 当前宿主能原生完成的能力优先委托宿主；宿主缺失的能力由 runtime 补齐。
- runtime 可以独立通过 CLI、daemon 和 Web UI 使用，也可以作为 Codex/Claude 的插件或
  MCP 服务被反向调用。
- 执行结果、会话状态、失败原因和兼容性降级必须可观察、可恢复、可测试。

### 2.1 非目标

- 不复制厂商的私有源码、隐藏 system prompt 或内部推理实现。
- 不要求不同厂商产生逐 token 相同的模型输出。
- 不以最低公共能力限制所有宿主；厂商独有能力可以作为扩展保留。
- 第一期不承诺安全执行不可信 Skill，也不承诺开放网络控制面。
- 第一期和第二期不提前实现尚未进入阶段范围的其他模型厂商。

### 2.2 第一期产品声明边界

第一期的“生产可用”仅指：

> 单机或受控团队环境、运行内容可信、凭据和网络边界由部署方控制的生产工作流。

安全与权限隔离暂不作为第一期完成门槛，但任何文档、UI 或发布说明不得把第一期描述为
“可安全运行不可信 Skill”或“可直接暴露到不可信网络”。

## 3. 核心架构原则

### 3.1 能力组合，而非厂商互斥

runtime 不把一个目录严格判定为“Claude 项目”或“Codex 项目”。发现过程收集所有已知
声明，再编译为统一组件图：

```text
Claude Code declarations --\
Codex declarations --------+--> Component Graph / Runtime IR --> Execution Kernel
Runtime native declarations-/             |                         |
                                          |                         +--> Model Provider
                                          +--> diagnostics          +--> Host Adapter
                                                                    +--> Tool Provider
```

混合组件必须遵循以下规则：

1. **并集优先**：互补的 Skill、Hook、MCP、工具和界面元数据同时保留。
2. **来源可追踪**：每个字段记录来源文件、格式、作用域和优先级。
3. **冲突显式**：不可合并字段产生 diagnostic，不得静默选择第一个。
4. **宿主原生优先**：当前宿主可原生执行且语义满足合同时，使用原生实现。
5. **runtime 补齐**：宿主不支持的声明由 runtime adapter 执行。
6. **不降级伪装**：降级执行必须报告 `DEGRADED` 及具体缺失能力。
7. **恢复一致**：resume 后使用同一组件快照、provider、策略和工具集合，除非显式迁移。

### 3.2 统一运行时 IR

统一 IR 至少包含以下稳定类型：

- `ComponentSource`：来源格式、文件、作用域、版本和优先级。
- `WorkflowSpec` / `WorkflowGraph`：Skill/command 的指令、参数、DAG、分支、并行、缓存、
  恢复和 invocation policy。
- `AgentSpec`：agent 指令、模型需求、工具、Skill、memory、MCP 和生命周期。
- `TeamSpec`：lead、成员、共享任务、消息、ownership 和团队生命周期。
- `GoalSpec`：可验证完成条件、预算、deadline、blocker 和停止策略。
- `MonitorSpec`：后台命令、逐行事件、timeout、persistent 和停止条件。
- `ChannelSpec`：外部事件身份、配对、offset、去重、附件、路由和确认语义。
- `AutomationSpec`：一次/周期/heartbeat 触发、时区、missed run 和并发策略。
- `PluginSpec`：组件集合、版本、依赖、interface、安装状态和 capability。
- `HookSpec`：事件、matcher、handler、timeout、决策和来源。
- `ToolSpec` / `ToolProviderSpec`：schema、执行端、幂等性和结果策略。
- `ModelRequirement` / `ModelCapabilities`：输入输出、工具、推理、多模态和上下文需求。
- `Session` / `Thread` / `Turn` / `Item`：持久会话和可恢复执行单元。
- `RuntimeEvent`：版本化、可重放的运行事件。
- `ArtifactRecord` / `EvidenceRecord`：内容引用、hash、类型、来源和验证状态。
- `ExecutionOutcome`：成功、失败、阻塞、取消、降级及证据。
- `CompatibilityReport`：支持状态、缺失项、冲突和建议执行后端。

### 3.3 适配器边界

runtime 使用四类适配器，避免把格式、模型和宿主耦合：

- **Format Adapter**：解析和编译 Claude Code、Codex 等声明。
- **Model Provider Adapter**：调用 OpenAI、Anthropic、DeepSeek、GLM 等模型 API。
- **Host Adapter**：接入 Codex app-server、Claude Code、独立 runtime 等宿主能力。
- **Tool Provider Adapter**：接入 runtime tools、MCP、浏览器、终端及厂商原生工具。

## 4. 完成状态和打勾规则

### 4.1 状态定义

- `MISSING`：没有实现。
- `PARTIAL`：只覆盖部分格式或行为，或依赖未声明的透传行为。
- `EMULATED`：runtime 有近似实现，但尚未证明宿主等价。
- `NATIVE_PASS_THROUGH`：子进程可能原生支持，但 runtime 不管理其状态和合同。
- `SUPPORTED`：合同测试通过，失败和恢复语义完整。
- `VERIFIED`：除合同测试外，版本化差分、压力和真实集成测试均通过。

### 4.2 勾选门槛

路线图中的任务只有同时满足以下条件才允许从 `[ ]` 改为 `[x]`：

- 有对应的目标编号和设计说明。
- 引用 `claude-codex-mechanism-map.html` 中一个或多个稳定能力 ID；新增能力先进入 inventory。
- 遵循 TDD，保留能复现旧缺口的失败测试。
- 单元、合同、集成测试全部通过。
- 涉及 Claude/Codex 兼容时，相应版本化 fixture 或差分测试通过。
- 涉及会话和状态时，崩溃恢复与并发测试通过。
- `evidence.md` 记录完整命令、退出码、通过数量和环境版本。
- 没有 `SKIP` 的必测项目；环境阻塞必须保持未勾选。
- 文档、CLI、API 和 UI 对能力状态的描述一致。
- 代码评审确认没有用 prompt 文案伪装未实现的执行语义。

已有代码不自动视为路线图完成。本文档中“当前基线”的 `[x]` 只表示已经观察到该能力，
不表示达到目标成熟度。

## 5. 实施前能力基线（历史快照）

以下内容记录 2026-07-11 开始一期改造前的差距，用于保留问题来源，不代表当前实现状态。
基线环境：Claude Code `2.1.177`、Codex CLI `0.142.4`。当时正式 selftest 为
`57/57` 通过，但 external layout、live strict 和 live QA 存在跳过项，因此不能据此认定
完整兼容或生产就绪。

### 5.1 已观察到的能力

- [x] 可发现 `.claude/skills`、根 `skills` 和多层 `SKILL.md`。
- [x] 可发现 Claude Markdown commands 和 agents。
- [x] 可解析 YAML frontmatter，并处理部分参数、model、effort、paths、memory、skills。
- [x] 可发现 `.claude-plugin/plugin.json` 的部分组件。
- [x] 可运行 command、prompt、skill 三类近似 hook handler。
- [x] 可调用 stdio、HTTP、SSE、WebSocket MCP，并覆盖 tools、部分 resources、OAuth 和 elicitation。
- [x] 有 runtime action loop、工具别名、Task/Agent、question pause、memory 和 transcript replay。
- [x] 有 CLI、Web UI、job/session 状态和内嵌 selftest。
- [x] 有 context budget、microcompact 和大结果落盘机制。
- [x] 可向 `codex exec` 传递 model、profile、config、sandbox 和 approval 参数。

### 5.2 当时主要缺口

| 领域 | 当前状态 | 缺口摘要 |
|---|---|---|
| Skill | PARTIAL | Codex `agents/openai.yaml` interface、policy、dependencies、状态、错误和 extra roots 未纳入统一模型 |
| Command | PARTIAL | Claude command 近似可用，但没有统一 WorkflowSpec 和完整冲突诊断 |
| Agent | EMULATED | worker 多为进程/状态模拟，不是真正持久 child thread；resume、steer、interrupt 不完整 |
| Plugin | PARTIAL | 仅主要识别 Claude manifest；Codex manifest、marketplace、apps、安装升级和分享缺失 |
| Hook | PARTIAL | 事件、handler、trust、hash、provenance、compact 生命周期和失败顺序不完整 |
| MCP | PARTIAL | prompts、completion、roots、sampling、logging、notifications、cancel、健康和重连不完整 |
| Dynamic Workflow | EMULATED | `Workflow` 当前主要写入 `workflows.json`，没有 DAG 执行、节点缓存、异步和节点级恢复 |
| Agent Teams | EMULATED | `TeamCreate` 当前主要写入 `teams.json`，没有共享任务、消息、ownership 和成员生命周期 |
| Background Monitor | EMULATED | `Monitor` 当前读取轻量状态，不会执行并监督后台命令或把 stdout 逐行转换为事件 |
| Goal | MISSING | 没有厂商中立 `GoalSpec`、可验证停止条件、预算和 blocker 出口 |
| Channels/Automations | MISSING | 没有身份、配对、offset、去重、附件、schedule 和 thread continuity 合同 |
| Browser/Computer Use | NATIVE_PASS_THROUGH | 未拆分能力合同；runtime 没有参考 Tool Provider 和恢复/证据语义 |
| Codex 原生能力 | NATIVE_PASS_THROUGH | AGENTS、config、plugin、thread、review、browser、computer、goal 等未由 runtime 管理 |
| Claude 连续会话 | EMULATED | 依赖 transcript 重建，不是稳定宿主 session |
| Codex 连续会话 | MISSING | 未接 app-server thread/turn，也未使用原生 exec resume |
| 执行正确性 | PARTIAL | 普通工具 `ERROR/BLOCKED` 后仍可能最终成功，存在 fail-open |
| 并发状态 | MISSING | JSON 全文件 read-modify-write 无锁，已实证并发损坏 |
| Provider 抽象 | MISSING | 目前是 CodexCLI 子进程封装，不是模型无关 provider API |
| 可维护性 | PARTIAL | 巨型模块、重复入口、内嵌大 selftest，合同边界不清晰 |
| 可移植性 | PARTIAL | 独立 root 测试曾出现 9/57 失败，存在仓库布局和环境硬依赖 |

### 5.3 2026-07-12 一期闭环快照

`scripts/capability_catalog.py phase-report --phase P1` 是当前一期状态的机器事实源：一期共 150
项能力，`MISSING=0`；其中 `PARTIAL=93`、`SUPPORTED=37`、`VERIFIED=10`、`EMULATED=4`、
`NATIVE_PASS_THROUGH=6`。全 catalog 仍有 6 个 `MISSING`，均属于第二期、第三期或安全后续。

本轮已补齐事务 Plugin lifecycle、持久异步 Hook、MCP Apps UI/headless projection，并将三者接入
生产 composition root。此前完成的统一 IR、Claude/Codex format adapter、OpenAI/Anthropic
provider、Codex/Claude/standalone host、连续 session、Workflow/Team/Goal/Monitor/Channel、Runtime
MCP、fail-closed Outcome、SQLite/WAL 和 20 会话恢复仍由已归档 OpenSpec 证据约束。

一期当前采用 macOS-first 业务验收。以下项目保留为明确的后续验证，不阻断 macOS 业务完成：

- Linux、Windows 当前 commit CI 与 wheel/install portability。
- OpenAI Responses 与 Anthropic Messages 官方 live provider。
- Codex App 与 Claude Code 真实用户 thread 内的反向 runtime 调用。
- 真实宿主 UI 的 MCP App 展示，以及部分高级声明/宿主等价行为。
- Legacy selftest 的 3 个环境项仍显式 SKIP；它们不作为 release evidence。

因此后续开发不得仅以“一期 `MISSING=0`”宣称 10/10 或生产正式发布；应继续把
`PARTIAL/EMULATED/NATIVE_PASS_THROUGH` 逐项提升到满足 acceptance 的 `SUPPORTED/VERIFIED`。

## 6. 总体阶段

| 阶段 | 核心范围 | 阶段出口 |
|---|---|---|
| 第一期 | 厂商中立内核；Claude Code + Codex 深度格式/宿主/模型支持；混合组件；Codex 反向调用 | 可信环境生产可用，两个宿主和两类原生模型后端完成版本化验收 |
| 第二期 | DeepSeek + GLM 原生模型、工具和平台能力；兼容接口与原生接口共存 | 两厂商普通与原生专有能力均完成能力协商和真实集成测试 |
| 第三期 | 其他厂商和生态适配 | 每个新厂商通过标准 adapter conformance kit，不修改内核语义 |

### 6.1 完整能力 inventory 与追踪规则

完整原子能力目录将维护在 `capabilities/catalog.yaml`，并由生成器产出仓库根目录的
`claude-codex-mechanism-map.html`、本文的统计摘要和 OpenSpec 校验索引。当前 HTML 中的 158 个
稳定能力 ID 是迁移输入，不再作为长期手工事实源。

本文档维护阶段目标和 checkbox；catalog 维护原子 inventory、状态、版本、证据和依赖；HTML
只负责展示。三者不得各自发明不同状态：

| 能力 ID 范围 | 领域 | 主要目标 | 阶段 |
|---|---|---|---|
| `KRN-*` | 统一 IR、合并、诊断、事件和 artifact | `P1-01` | 一期核心 |
| `FMT-*`、`HOK-*` | Claude/Codex 格式、Plugin、Hook、Workflow/Monitor/Channel 声明 | `P1-02`、`P1-03`、`P1-04` | 一期；marketplace 生态三期 |
| `MCP-*` | MCP 完整协议、健康恢复、runtime 反向服务 | `P1-13`、`P1-10` | 一期 |
| `PRV-01..12` | Provider 内核、OpenAI、Anthropic | `P1-05` | 一期 |
| `PRV-13..14` | DeepSeek、GLM 原生 Provider | `P2-01`、`P2-02`、`P2-03` | 二期 |
| `PRV-15` | 其他模型厂商 | `P3-*` | 三期 |
| `HST-*`、`SES-*` | Host adapter、混合原生执行、连续会话 | `P1-06`、`P1-10` | 一期 |
| `ORC-*`、`BG-*` | Workflow、Agent Teams、Goal、Monitor、Channels、Automations | `P1-14`、`P1-08` | 一期 |
| `TLS-*` | 工具、Browser、Computer Use、LSP 和 Tool Provider | `P1-13`、`P1-06` | 一期参考实现；生态三期 |
| `COR-*` | 结构化执行正确性 | `P1-07` | 一期核心 |
| `STA-*` | 事务状态、lease、20 会话、retention | `P1-08` | 一期核心 |
| `PER-*` | 性能、上下文、token 和 backpressure | `P1-09` | 一期 |
| `PRD-*` | 测试、可移植、发布和产品规则 | `P1-11`、`P1-12` | 一期持续 |
| `SEC-*` | 已知安全债务 | 独立安全路线 | 当前阶段不阻断，但不得删除或隐瞒 |

新 change 必须同时引用阶段目标和原子能力 ID，例如 `P1-14 / ORC-03 / ORC-04`。若外部
厂商新增公开能力，先给 inventory 分配 ID、冻结版本和必要性，再决定纳入当前阶段或后续阶段；
不能因为表中没有旧条目就静默忽略。

每个 catalog 条目必须记录：`kind`、`vendor`、`surface`、`spec_version`、`stability`、
`source`、`requirement`、`phase`、`milestone`、`targets`、`dependencies`、`status`、
`execution_modes`、测试 ID、evidence 和 `last_verified`。`stability` 仅允许：
`STABLE / EXPERIMENTAL / OBSERVED / RUNTIME_EXTENSION`。

能力成熟度统一使用：`MISSING / PARTIAL / EMULATED / NATIVE_PASS_THROUGH / SUPPORTED /
VERIFIED / DEPRECATED / BLOCKED_BY_UPSTREAM`。某次执行结果继续独立使用
`SUCCESS / FAILED / BLOCKED / CANCELLED / DEGRADED`，两套状态不得混用。

## 7. 第一期：Claude Code + Codex

第一期总范围不变，但拆成五个可以独立发布和关闭的工程列车。后一个列车可以在前一个列车
接口冻结后并行启动，但不得绕过前置 release gate。

| 发布列车 | 工程范围 | 关联目标 | 可交付出口 |
|---|---|---|---|
| `P1.0` 治理与正确内核 | catalog、生成器、版本档案、IR、Outcome、SQLite/WAL | `P1-01`、`P1-07`、`P1-08`、`P1-11`、`P1-12` | 单一事实源生成无漂移；fail-open 归零；20 会话状态不损坏 |
| `P1.1` Claude/Codex 格式 | Skill、Command、Agent、Plugin、Hook、MCP config、混合声明 | `P1-02`、`P1-03`、`P1-04` | 冻结字段 100% 有状态；双方及 mixed differential 全绿 |
| `P1.2` 原生 Provider 与连续会话 | OpenAI、Anthropic、Codex/Claude/Standalone Host、session | `P1-05`、`P1-06` | 10 轮、重启、resume、fork、steer、cancel 全绿且不全量重发 |
| `P1.3` 高阶执行机制 | MCP/ToolProvider、Workflow、Teams、Goal、Monitor、Channels、Computer Use | `P1-13`、`P1-14`、`P1-06` | 每类至少一个真实 E2E；daemon 重启可恢复且不重复终态 |
| `P1.4` 嵌入与 macOS 业务发布 | 双向 runtime MCP、性能、doctor、retention、运维 | `P1-09`、`P1-10`、`P1-11`、`P1-12` | Codex/Claude 反向调用闭环；macOS business gate 通过 |

详细工程任务、文件边界、依赖、验证命令和三期交付顺序见
`docs/UNIVERSAL_AGENT_RUNTIME_IMPLEMENTATION_PLAN_CN.md`。

### P1-01 厂商中立内核与统一 IR

- [ ] 定义并版本化第 3.2 节全部 IR 类型和序列化 schema。
- [ ] 将 discovery、merge、validation、execution 分成独立模块和接口。
- [ ] 实现来源追踪、scope、优先级、冲突 diagnostic 和 deterministic merge。
- [ ] 支持同一目录同时存在 `.claude-plugin`、`.codex-plugin`、Skill、Agent、Hook、MCP。
- [ ] 实现 `SUPPORTED / DEGRADED / UNSUPPORTED / BLOCKED` 兼容报告。
- [ ] 对未知字段默认保留并报告，不静默丢弃。
- [ ] 定义 `WorkflowGraph`、`TeamSpec`、`GoalSpec`、`MonitorSpec`、`ChannelSpec`、
  `AutomationSpec`、`ArtifactRecord` 和 `EvidenceRecord`。
- [ ] 建立 adapter 注册表和架构依赖门禁，新 adapter 不修改 execution kernel 状态机。

完成定义：相同 fixture 无论发现顺序如何都生成相同 IR；混合 fixture 的互补声明全部存在，
冲突声明产生稳定 diagnostic；IR round-trip 不丢失受支持字段。

验收：schema 测试、property-based merge 测试、golden fixtures、未知字段和冲突测试。

### P1-02 Claude Code Format Adapter

- [ ] 完整列出并实现目标 Claude Code 版本的 Skill、command、agent frontmatter 字段。
- [ ] 实现 project/user/managed/plugin 发现作用域和优先级。
- [ ] 实现参数替换、动态上下文、supporting files、nested skill 和 `context: fork` 合同。
- [ ] 实现 `.claude-plugin` 组件、namespace、启停和公开生命周期。
- [ ] 实现 Claude hook 事件、matcher、payload、handler、决策、timeout 和退出码合同。
- [ ] 实现 Claude MCP 配置、环境展开、OAuth/helper 和健康诊断。
- [ ] 实现 `.claude/workflows/`、Workflow tool、`agent()/parallel()/pipeline()/phase()`、
  `scriptPath`、节点缓存、异步运行和 `resumeFromRunId` 的声明编译。
- [ ] 实现 Agent Teams、Monitor、Channels 和 Goal/Stop Hook 到统一 IR 的映射。
- [ ] 建立目标版本全部公开 Hook 事件的能力矩阵，保留无法等价的 vendor extension。
- [ ] 建立公开样本库和 Claude Code 黑盒差分 harness。

完成定义：目标版本公开格式字段 100% 有明确状态；支持字段差分通过；不支持的私有能力明确
报告，不能被默默近似为成功。

验收：官方/公开 plugin fixtures、真实 Claude Code 探针、loader golden、hook 顺序和 payload
差分、MCP conformance。

### P1-03 Codex Format Adapter

- [ ] 支持 Codex Skill 的 `SKILL.md`、`agents/openai.yaml` interface/policy/dependencies、
  extra roots、scope 和 enable 状态。
- [ ] 支持 `AGENTS.md` 层级、作用域、覆盖顺序和 instruction source provenance。
- [ ] 支持项目/用户/managed config、requirements 和 permission profile 的可观察合同。
- [ ] 支持 `.codex-plugin/plugin.json`、interface、skills、hooks、MCP、apps 元数据。
- [ ] 支持 Codex plugin marketplace 的查询、安装、卸载、升级和状态诊断。
- [ ] 支持 Codex hook handler、trust/hash/provenance、pre/post compact 等公开生命周期。
- [ ] 支持 config/profile/requirements、plugin Apps/connectors/interface 和授权状态。
- [ ] 使用 app-server schema/实时 API 建立版本化 Codex conformance fixtures。
- [ ] 将 thread goal、collaboration/multi-agent、automations、browser/computer 和 app-server
  events 编译为统一能力描述，而不是只记录子进程透传。

完成定义：runtime 对 Codex 原生声明的解析结果与 app-server 返回的 skills/plugins/hooks/config
状态一致；不是仅依赖子进程偶然加载。

验收：app-server 差分、CLI/app-server 集成、scope/enable/change notification 测试、plugin
安装生命周期测试。

### P1-04 混合组件执行

- [ ] 实现 Claude + Codex Skill/Plugin 声明合并。
- [ ] 相同能力按 canonical identity 去重，不重复触发 Skill、Hook 或 MCP。
- [ ] 互补能力同时启用，例如 Claude agent + Codex Skill interface + runtime MCP。
- [ ] 定义 model、effort、permission、hook 和 namespace 冲突优先级。
- [ ] 为宿主原生、runtime 执行和降级执行生成可观察 execution plan。
- [ ] resume 时固定组件快照，并支持显式迁移到新版本。

完成定义：混合 fixture 在 Codex host、Claude host 和独立 runtime 中得到等价的能力集合；
宿主差异只出现在明确记录的 extension/degradation 中。

验收：三种宿主矩阵、重复 hook 防护、冲突 golden、session snapshot/reload 测试。

### P1-05 Model Provider 抽象及 OpenAI/Anthropic 原生支持

- [ ] 定义 provider 接口：capabilities、create/resume turn、stream、tool call、structured output、
  token usage、cancel、retry 和 error taxonomy。
- [ ] 实现 OpenAI Responses 原生 adapter，而非仅封装 `codex exec`。
- [ ] 实现 Anthropic Messages 原生 adapter，包括其原生工具、stream、prompt caching 和扩展字段。
- [ ] 实现 capability negotiation 和 model requirement routing。
- [ ] 实现 provider 配置、凭据引用、模型目录、context window 和费率/限流状态。
- [ ] 实现 provider contract test kit，供第二、三期复用。
- [ ] 统一流式 text/reasoning/tool/usage 事件、多模态 content reference、缓存、限流、
  Retry-After、fallback 和 capability-preserving routing。

完成定义：同一个纯 runtime Workflow 可在 OpenAI 和 Anthropic 原生 API 上运行；模型能力不足
时在调用前报告，而不是运行中随机失败；provider error 映射稳定。

验收：录制/回放合同测试、真实 API smoke、流中断、429/5xx、工具调用、结构化输出、取消和
token usage 测试。真实 API 测试缺凭据时不得勾选本项。

### P1-06 Host Adapter 与连续会话

- [ ] 实现 Codex app-server adapter，使用 thread/turn/item 和结构化通知。
- [ ] 实现 Codex thread start/resume/fork/compact/rollback/archive/delete。
- [ ] 实现 turn steer/interrupt、approval、review、goal、multi-agent 和 token usage。
- [ ] 实现 Codex browser/computer use、web search、图片输入/生成、workspace dependencies 能力接入。
- [ ] 实现 Claude Code host adapter，使用其公开 session/stream/permission 能力。
- [ ] 实现独立 host adapter，支持无 Codex/Claude 客户端时运行 provider + runtime tools。
- [ ] 初始执行、pause、answer、resume 和 fork 使用同一权限及组件语义。
- [ ] 实现 plan/review/execution mode、approval request/response 和 parallel session/Agent View 合同；
  resume 后模式与待处理审批不得漂移。
- [ ] 实现 turn/session/project/user/agent memory scope、来源和晋升；项目事实以 artifact 为权威。
- [ ] 将 Workflow、Team、Goal、Monitor、Channel、Automation、Browser 和 Computer Use 映射为
  宿主原生能力或 runtime 后端；两者可在同一 Skill 中组合。
- [ ] Computer Use 与 Browser 分开协商；一期至少交付各一个可恢复、可留证据的参考后端。

完成定义：10 轮连续会话不重发完整历史；进程重启后可继续；fork 不污染父会话；Codex 和
Claude host 的能力降级可预测且有报告。

验收：10 轮 continuity、重启恢复、fork 隔离、compact、steer/interrupt、pending question、
宿主断连重连测试，以及 token 重复量基准。

### P1-07 执行正确性

- [ ] 定义 `ExecutionOutcome` 状态机和终态不变量。
- [ ] 任一必需工具 `ERROR/BLOCKED/CANCELLED` 时默认不得最终 PASS。
- [ ] 只有显式 optional/recovered 工具失败可以继续成功，并记录依据。
- [ ] gate 只消费结构化 outcome 和证据，不相信模型文字声明。
- [ ] 实现幂等键、重复 tool call 处理、timeout、cancel 和补偿语义。
- [ ] 所有未知异常进入失败终态，不生成半成功状态。

完成定义：已知 `CLAIMED_SUCCESS + tool ERROR` 探针返回失败；每个终态都有机器可读原因、
工具状态和证据；CLI/API/UI 显示一致。

验收：状态机 exhaustive test、失败注入、进程 kill、重复事件、timeout/cancel、gate
fail-open 回归测试。

### P1-08 状态、并发和 20 会话可靠性

- [ ] 用 SQLite/WAL 事务状态库替换共享 JSON read-modify-write；大内容使用 content-addressed blob。
- [ ] 定义 migration、schema version、backup、recovery 和 retention。
- [ ] 实现 session lease、job claim、heartbeat、幂等事件和单会话顺序保证。
- [ ] daemon/supervisor 可恢复 interrupted job，并区分可重试和不可重试步骤。
- [ ] 支持至少 20 个活跃会话并发读写、流式事件、取消和恢复。
- [ ] CLI、UI、host adapter 通过同一 repository API 访问状态。
- [ ] 持久化 Workflow run/node、Team membership/message、Goal progress、Monitor process、
  Channel identity/offset/dedup、Automation trigger 和 Artifact/Evidence ledger。
- [ ] 为外部事件实现 ack、乱序、重复投递、慢消费者和 backpressure 合同。

完成定义：20 个会话压力测试连续运行 30 分钟，无损坏、串话、丢事件和重复终态；随机 kill
并重启后状态一致；数据库 integrity check 通过。

验收：20-session soak、并发 property test、kill -9 recovery、WAL checkpoint、migration
upgrade/downgrade policy、retention 测试。固定 workload 为 5 个纯会话、5 个工具密集会话、
4 个 MCP 会话、3 个 workflow/agent 会话和 3 个 pause/resume/cancel 会话；连续 2 小时并重复
3 次。每 10 分钟随机终止一个 worker，要求数据损坏、串话、丢失终态和重复副作用均为 0，
daemon 恢复 RTO 不超过 60 秒。

### P1-09 性能和 token 效率

- [ ] 建立启动延迟、turn 延迟、token、内存、事件吞吐和状态大小基线。
- [ ] 常驻 host/provider 连接，移除 strict 每步新建 CLI 进程和全量上下文重发。
- [ ] 使用真实 provider context window 和 token usage 驱动预算。
- [ ] 实现增量 context assembly、原生/远端 compaction 和可重放摘要。
- [ ] 大工具结果使用引用、分页、检索和按需展开。
- [ ] 评估 RTK 类项目；仅在基准证明有效且不破坏语义时接入可插拔 result compressor。
- [ ] 定义 backpressure、队列上限和 per-session resource quota。

完成定义：相同 10 轮任务相较当前基线，重复输入 token 至少下降 50%，除首轮外不产生每步
CLI 冷启动；20 会话内存和延迟满足发布时冻结的 SLO，结果正确性无回退。

验收：固定 corpus A/B benchmark、语义 golden、p50/p95、token usage、内存峰值、长结果
和 backpressure 测试。`P1.0` 关闭前冻结 corpus 和基线；`P1.2` 实现前冻结发布 SLO。最低硬门槛：
10 轮重复输入 token 较基线下降至少 50%，语义 corpus 通过率不得下降，资源和延迟数值必须在
实现前写入对应 change，Close 阶段不得放宽。

### P1-10 Codex/Claude 反向调用 runtime

- [ ] 将 runtime 暴露为标准 MCP server，提供 discovery、compatibility、start、continue、answer、
  events、cancel 等工具。
- [ ] 提供 Codex plugin + Skill，使 Codex 能发现并调用 runtime。
- [ ] 提供 Claude Code plugin/Skill，使 Claude Code 能发现并调用 runtime。
- [ ] host 可把不完全支持的外部 Skill 交给后台 runtime session。
- [ ] 支持进度流、用户问题、取消、恢复和最终结果回传原 host thread。
- [ ] 支持后台 Workflow、Team、Monitor、Channel 事件和 artifact 的订阅与回传。
- [ ] 防止递归路由和 runtime 自调用死循环。

完成定义：用户只在 Codex App 中发出请求，Codex Skill 调用 runtime MCP，runtime 运行一个
Claude 格式 Skill，并把问题、进度和结果返回同一 Codex thread；Claude 方向有对称 smoke。

验收：真实 Codex App E2E、Claude Code E2E、后台重启、question round-trip、cancel、递归
防护和双向 artifact 测试。

### P1-11 测试与可移植性

- [ ] 将 2,800 行内嵌 selftest 拆为标准、可独立运行的测试套件。
- [ ] 建立 adapter conformance kit、fixture version 和 golden 更新流程。
- [ ] 在干净临时目录和独立 checkout 中运行，不依赖特定 Skill 仓库。
- [ ] 当前覆盖 macOS 和独立 root；Linux、Windows、多 Python 和无可选依赖环境进入独立兼容阶段。
- [ ] 区分 hermetic、recorded integration、live provider、live host 和 soak suite。
- [ ] CI 必测项目不允许静默 `SKIP`；外部凭据 suite 使用明确的 release gate。
- [ ] 生成兼容矩阵和测试证据清单。

完成定义：独立 root 与正式 root 结果一致；macOS 核心测试通过；release evidence 能追踪每个
目标编号；任何 fixture 缺失都会使对应 gate 失败。

验收：clean checkout CI、matrix CI、package/install smoke、path/locale/shell variation、无
Claude repo 环境和最小依赖测试。

### P1-12 可维护性和产品化规则

- [ ] 在仓库开发规则中固化本节原则，所有后续 change/PR 必须引用目标编号。
- [ ] 拆分 `runtime.py`、`tool_executor.py`、`server.py`、`selftest.py` 的多重职责。
- [ ] 收敛 CLI 入口为一个受支持入口和稳定 public API。
- [ ] 定义版本策略、schema migration、deprecation、release notes 和 rollback。
- [ ] 定义能力目录、兼容状态页、diagnostic/doctor 和运维手册。
- [ ] 实现 session retention、归档、容量告警和自动清理策略。
- [ ] 建立 SLO、错误预算、发布 checklist 和回归阻断规则。
- [ ] 自动检查每个 OpenSpec change 同时引用阶段目标和能力 ID，并检查完成证据。

完成定义：新 provider/format/host adapter 不需要修改 execution kernel；核心模块职责单一；
发布产物可安装、升级、回滚和诊断；开发规则能阻止无测试兼容声明。

验收：架构依赖测试、public API test、package smoke、migration/rollback rehearsal、doctor
golden、文档链接检查和 release dry-run。

### P1-13 MCP 与 Tool Provider 完整合同

- [ ] 完成 MCP initialize/capability negotiation 及 stdio、Streamable HTTP、SSE 等目标 transport。
- [ ] 完成 tools、resources/templates/subscriptions、prompts、elicitation、sampling、roots、
  completion、长任务、progress/cancel、logging 和 change notifications。
- [ ] 保留 instructions、client/server info、annotations、icons 和未知协议扩展；实现至少一个
  MCP Apps/UI resource 参考宿主及 headless fallback。
- [ ] 实现 MCP server 健康、退避重连、stdio 子进程监督、OAuth/helper 状态和动态能力变更。
- [ ] 定义稳定 `ToolProvider` API，将文件、shell、web、browser、computer、LSP、多模态和
  vendor native tools 统一接入，但保留各自扩展。
- [ ] 所有 tool/MCP 调用使用统一 timeout、cancel、stream、artifact、error 和 Outcome 语义。

完成定义：目标 MCP 协议能力 inventory 没有未解释缺口；已配置但握手失败的 server 显示为
不可用；新增 Tool Provider 不修改 action loop；Browser 与 Computer Use 不再混为同一能力。

验收：MCP conformance servers、动态 list changed、断线重连、sampling/elicitation 嵌套、取消
race、至少一个 Browser 和一个 Computer Use 参考 Tool Provider E2E。

### P1-14 Workflow、Teams、Goal 与后台事件

- [ ] 真正执行 `WorkflowGraph` 的依赖、branch、parallel、pipeline、phase、节点缓存、异步和
  节点级 resume；不得以写入 `workflows.json` 作为完成。
- [ ] 实现真实 child thread/subagent 和 `TeamSpec` 的 lead、成员、共享任务、消息、ownership、
  handoff、interrupt 和成员生命周期；不得以写入 `teams.json` 作为完成。
- [ ] 实现厂商中立 `GoalSpec`，将 Codex thread goal 与 Claude Stop Hook/completion contract
  映射到可验证完成条件、预算、deadline 和 blocker 出口。
- [ ] 实现 `MonitorSpec`：启动后台命令、stdout 每行生成事件、timeout/persistent、`TaskStop`
  和 session shutdown；不得以读取 session 状态作为完成。
- [ ] 实现 `ChannelSpec` 的身份、配对、attachment、offset、dedup、ack、重放和路由；一期至少
  一个真实 push channel E2E。
- [ ] 实现 `AutomationSpec` 的 schedule/heartbeat、时区、missed run、并发策略和 thread continuity；
  一期至少一个 Codex automation 与一个 runtime schedule E2E。

完成定义：这些能力在 Claude、Codex 或独立 host 中使用同一内核状态；宿主有原生实现时可
混用，缺失时 runtime 补齐；daemon 重启后 workflow、team、goal、monitor、channel 和 schedule
均能按合同恢复且不重复终态。

验收：真实 Claude Workflow/Monitor/Channel fixture、Codex goal/collaboration/automation E2E、
混合 Skill、kill recovery、乱序/重复 channel event、成员失败、节点失败传播和 Goal 假完成回归。

## 8. 第二期：DeepSeek + GLM

第二期不是只增加 OpenAI-compatible URL，而是同时覆盖兼容接口和厂商原生专有能力。
第二期复用一期已经完成的 Workflow、Team、Goal、Monitor、Channel、Session 和状态内核，
只增加 DeepSeek/GLM 的模型、工具、多模态和平台专有能力映射，不复制一套厂商专用编排器。

### P2-01 DeepSeek 原生 Provider

- [ ] 支持 DeepSeek 官方原生模型目录、鉴权、stream 和错误语义。
- [ ] 支持原生 reasoning 字段、思考模式和模型能力元数据。
- [ ] 支持原生 tool calling、structured output、上下文/缓存和 token usage。
- [ ] 支持 DeepSeek 的代码补全/FIM 等正式公开接口（若目标版本提供）。
- [ ] 支持兼容 adapter 与原生 adapter 自动选择和显式覆盖。
- [ ] 建立版本化真实 API、record/replay 和错误注入测试。
- [ ] 将鉴权/错误、stream、reasoning、tool calling、structured output、context/cache、usage、
  multimodal 和 FIM 分配独立能力 ID，不以一个聚合 Provider 条目代替验收。

完成定义：DeepSeek 公开原生能力矩阵中纳入范围的项目全部为 `VERIFIED`；通过兼容接口会
丢失的能力能自动切到原生 adapter 或明确报告。

### P2-02 GLM 原生 Provider

- [ ] 支持智谱 GLM 官方原生模型目录、鉴权、stream 和错误语义。
- [ ] 支持原生 reasoning、tool calling、structured output、token usage 和缓存。
- [ ] 支持公开的联网搜索、知识库、文件、多模态、异步/智能体能力（按冻结版本矩阵）。
- [ ] 支持 GLM 原生事件和结果映射到 Runtime IR。
- [ ] 支持兼容 adapter 与原生 adapter 自动选择和显式覆盖。
- [ ] 建立版本化真实 API、record/replay 和错误注入测试。
- [ ] 将鉴权/错误、stream、reasoning、tool calling、structured output、context/cache、usage、
  multimodal、搜索、知识库、文件和异步 agent 分配独立能力 ID。

完成定义：GLM 冻结版本公开能力矩阵全部有明确状态；纳入范围的专有能力均可由 Skill
声明需求并被 capability router 正确选择。

### P2-03 第二期跨 Provider 验收

- [ ] 同一个厂商中立 Workflow 在 OpenAI、Anthropic、DeepSeek、GLM 上通过。
- [ ] 混合 Skill 可以声明厂商专有能力和通用 fallback。
- [ ] provider 切换、失败转移和 resume 迁移规则明确且可测试。
- [ ] 四 provider 的 token、错误、工具、结构化输出和流事件使用统一观测模型。
- [ ] 第二期 20 会话混合 provider soak 通过。

完成定义：四 provider conformance suite 和真实 smoke 全绿，无未声明降级；第一期兼容矩阵
无回归。

## 9. 第三期：其他厂商

第三期厂商列表在第二期 Close 评审后冻结。候选包括 Gemini、Qwen、Kimi、豆包、MiniMax、
Ollama、vLLM 和 LM Studio。

- [ ] 根据用户需求、公开 API 稳定性和独有能力选择厂商顺序。
- [ ] 每个厂商先完成 capability inventory 和版本冻结。
- [ ] 同时评估兼容 adapter 与原生 adapter，不以“OpenAI-compatible 可调用”作为完成。
- [ ] 使用第一期 provider conformance kit，不为单一厂商修改内核状态机。
- [ ] 更新混合 provider、宿主和格式兼容矩阵。
- [ ] 每个厂商通过真实 API、错误注入、resume 和 20 会话混合 soak 后才可发布。
- [ ] 扩展具体 Channel connector、Computer Use 后端和 marketplace 生态，但保持统一合同。

## 10. 十维最终验收

安全与权限隔离按当前决策延期，不阻断第一、二期可信环境发布；其余维度按以下规则评分。

| 维度 | 10 分门槛 |
|---|---|
| 功能覆盖 | 阶段范围内 capability inventory 无未解释缺口；核心工作流 E2E 全绿 |
| 格式兼容 | 冻结版本公开字段 100% 有状态；支持项差分全绿；未知项不静默忽略 |
| 交互与续接 | 原生/稳定 session；10 轮、重启、fork、pause/resume、steer/interrupt 全绿 |
| 安全与信任链 | 延期；发布声明严格限定可信内容环境 |
| 权限隔离一致性 | 延期；仍要求权限状态不得在 resume 时静默漂移 |
| 执行正确性 | fail-open 探针归零；所有终态可证明；失败注入和状态机测试全绿 |
| 并发与状态 | 20 会话 30 分钟 soak、kill recovery、integrity check 全绿 |
| 性能与扩展 | 达到冻结 SLO；10 轮重复 token 较基线下降至少 50%；adapter 可插拔 |
| 测试与可移植 | macOS clean checkout、独立 root 和必需业务 live gates 全绿；跨平台验证在兼容阶段单独评分 |
| 可维护与产品化 | adapter 不修改内核；稳定 API/migration/release/doctor/retention 全部具备 |

任何一项未达到门槛时，不得在发布说明中标记为 10 分。评分必须链接到当次 release evidence，
不能沿用历史测试结果。

## 11. PDAC 执行模板

每个目标编号使用独立 change，按以下步骤推进：

### Plan

- 引用目标编号和当前缺口证据。
- 冻结外部格式/API/宿主版本。
- 写出行为合同、数据迁移、失败语义和验收命令。
- 明确不在本 change 内处理的项目。

### Do

- 先写失败测试并观察预期失败。
- 实现最小行为，再重构边界。
- 每个任务更新 checklist，但不提前勾选目标完成。

### Assess

- 运行 unit、contract、integration、differential 和适用的 soak suite。
- 对照本文逐条检查，记录未覆盖字段、SKIP、性能变化和兼容性降级。
- 重新运行当前阶段全部回归，不只运行新增测试。

### Close

- 修复 Assess 缺口或保持目标未完成。
- 在 change 的 `evidence.md` 写入完整证据。
- 回到本文更新 checkbox、状态和兼容矩阵。
- 更新 release notes、migration/rollback 和下一项依赖。

## 12. 发布证据目录约定

建议每个 change 使用以下结构：

```text
openspec/changes/<target-id>-<name>/
  proposal.md
  design.md
  tasks.md
  evidence.md
```

`evidence.md` 至少记录：

- 目标编号和验收条款。
- git commit、runtime 版本、OS、Python、宿主和 provider 版本。
- 完整测试命令、退出码、通过/失败/跳过数量。
- 差分 fixture 版本和 live service 版本。
- 并发、token、延迟和内存数据。
- 已知降级、未完成项和回滚方法。

## 13. 首批实施顺序

一期内部按发布列车和依赖顺序实施：

1. `P1.0`：能力治理 change → `P1-01` IR → `P1-07` Outcome → `P1-08` SQLite/WAL。
2. `P1.1`：`P1-02` Claude adapter → `P1-03` Codex adapter → `P1-04` 混合组件。
3. `P1.2`：`P1-05` OpenAI/Anthropic provider → `P1-06` host/session。
4. `P1.3`：`P1-13` MCP/ToolProvider → `P1-14` 高阶机制 → Browser/Computer 参考后端。
5. `P1.4`：`P1-09` 性能 → `P1-10` 反向调用 → `P1-11` 发布矩阵 → `P1-12` 产品化 Close。

其中 `P1-11` 和 `P1-12` 不是最后才开始；它们从第一项 change 起持续执行，最后完成阶段
级验收。安全与权限隔离进入独立后续路线，不得通过删除现有安全检查来实现本路线功能。

<!-- CAPABILITY_SUMMARY_START -->
> Catalog 自动摘要：共 158 项；里程碑分布：`P1.0` 25 项、`P1.1` 23 项、`P1.2` 34 项、`P1.3` 47 项、`P1.4` 20 项、`P2` 2 项、`P3` 3 项、`security-later` 4 项。
> 当前成熟度分布：`MISSING` 6 项、`NATIVE_PASS_THROUGH` 2 项、`PARTIAL` 6 项、`SUPPORTED` 114 项、`VERIFIED` 30 项。
> 此区块由 `scripts/generate_capability_docs.py` 生成，禁止手工编辑。
<!-- CAPABILITY_SUMMARY_END -->
