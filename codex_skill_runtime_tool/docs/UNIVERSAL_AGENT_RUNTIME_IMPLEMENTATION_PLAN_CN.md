# Universal Agent Runtime 三期工程实施方案

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按一期 Claude Code + Codex、二期 DeepSeek + GLM、三期其他厂商与生态的顺序，
把现有兼容原型演进为可信内容环境下可生产使用、模型无关、格式可组合的 Agent Runtime。

**Architecture:** 使用机器可读 capability catalog 管理版本和证据；外部格式通过 Format
Adapter 编译为版本化 Runtime IR；Execution Kernel 只依赖 Model Provider、Host Adapter 和
Tool Provider 接口；会话、事件、Workflow 和后台任务统一持久化到 SQLite/WAL 与内容寻址存储。

**Tech Stack:** Python 3、SQLite/WAL、JSON Schema、YAML、OpenSpec、Claude Code CLI/SDK、
Codex app-server、OpenAI Responses API、Anthropic Messages API、MCP、Playwright。

---

## 1. 执行规则

1. 每个工作包使用独立 OpenSpec change，名称以发布列车和目标编号开头。
2. change 必须引用 `UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md` 目标和 capability ID。
3. Do 之前冻结外部版本、行为合同、性能 workload、失败语义和数据迁移。
4. 先编写能复现当前缺口的测试并观察失败，再写实现。
5. 每个发布列车产生可安装、可回滚的内部版本，不等待整个一期才首次集成。
6. `P1.0` 完成后，能力状态只能修改 `capabilities/catalog.yaml`，HTML 和 Markdown 摘要由生成器更新。
7. 安全延期不授权删除现有安全检查；发布始终声明只支持可信内容和受控网络环境。

## 2. 目标文件结构

```text
codex_skill_runtime_tool/
  capabilities/
    catalog.yaml
    schema.json
    versions/
      claude-code-2.1.177.yaml
      codex-0.142.4-stable.yaml
      codex-0.142.4-experimental.yaml
      mcp-2025-03-26.yaml
      mcp-2025-11-25.yaml
  scripts/
    capability_catalog.py
    generate_capability_docs.py
    validate_change_evidence.py
  codex-skill-runtime-core/
    runtime/
      catalog/
      ir/
      outcomes/
      state/
      adapters/
        formats/
        providers/
        hosts/
        tools/
      orchestration/
      services/
    tests/
      characterization/
      unit/
      contract/
      differential/
      integration/
      soak/
      fixtures/
  docs/
    UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md
    UNIVERSAL_AGENT_RUNTIME_IMPLEMENTATION_PLAN_CN.md
```

新目录按职责创建。旧模块先由 characterization tests 固定行为，再逐步把逻辑迁移到新包；
迁移完成前，旧 public CLI 通过薄 facade 调用新 service，不进行一次性重写。

## 3. 第一期：Claude Code + Codex

### 目标追踪矩阵

| 目标编号 | 主工作包 | 持续协作工作包 |
|---|---|---|
| `P1-01` | `P1.0-B` Runtime IR | `P1.1-C` 混合组件 |
| `P1-02` | `P1.1-A` Claude Adapter | `P1.3-C` Claude 高阶机制 |
| `P1-03` | `P1.1-B` Codex Adapter | `P1.2-B` Codex Host |
| `P1-04` | `P1.1-C` 混合组件 | `P1.2-B`、`P1.3-C` |
| `P1-05` | `P1.2-A` Provider Core | `P1.4-B` 性能基准 |
| `P1-06` | `P1.2-B` Host/Session | `P1.3-B` Browser/Computer |
| `P1-07` | `P1.0-C` Outcome | 所有后续工作包 |
| `P1-08` | `P1.0-D` SQLite/WAL | `P1.3-C` 持久编排 |
| `P1-09` | `P1.4-B` 性能与上下文 | `P1.2-A`、`P1.2-B` |
| `P1-10` | `P1.4-A` 反向调用 | `P1.3-A` Runtime MCP |
| `P1-11` | 各列车测试目录 | `P1.4-C` 发布矩阵 |
| `P1-12` | `P1.0-A` 治理 | `P1.4-C` 产品化 Close |
| `P1-13` | `P1.3-A` MCP | `P1.3-B` ToolProvider |
| `P1-14` | `P1.3-C` 高阶机制 | `P1.0-D` 持久状态 |

### P1.0 治理、正确性和事务内核

#### 工作包 P1.0-A：Capability Catalog

**目标：** 修正格式事实，建立唯一能力事实源和自动一致性门禁。

**Files:**

- Create: `capabilities/schema.json`
- Create: `capabilities/catalog.yaml`
- Create: `capabilities/versions/*.yaml`
- Create: `scripts/capability_catalog.py`
- Create: `scripts/generate_capability_docs.py`
- Create: `codex-skill-runtime-core/tests/unit/test_capability_catalog.py`
- Modify: `claude-codex-mechanism-map.html`
- Modify: `docs/UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md`
- Modify: `openspec/project.md`

- [x] 将现有 158 个 ID 迁移到 catalog，并把 Codex Skill interface 修正为 `agents/openai.yaml`。
- [x] 为每项记录 kind、vendor、surface、spec version、stability、来源、状态、依赖、测试和证据。
- [x] 从 catalog 生成 HTML 数据、统计和目标账本摘要。
- [x] 实现 ID 唯一、枚举合法、依赖存在、阶段与目标映射、证据路径和版本档案校验。
- [x] 为 HTML 增加控件 label、table caption/header scope，并让安全后续进入阶段统计。

验证：

```bash
python3 codex_skill_runtime_tool/scripts/capability_catalog.py validate
python3 codex_skill_runtime_tool/scripts/generate_capability_docs.py --check
```

Expected：两条命令退出码为 0；158 个迁移 ID 唯一；生成文件没有 diff；所有引用路径存在。

#### 工作包 P1.0-B：Runtime IR 和 Adapter Ports

**目标：** 建立厂商中立类型和依赖方向，阻止厂商分支进入 execution kernel。

**Files:**

- Create: `runtime/ir/models.py`
- Create: `runtime/ir/schema.py`
- Create: `runtime/ir/merge.py`
- Create: `runtime/adapters/ports.py`
- Create: `runtime/catalog/registry.py`
- Create: `tests/unit/test_ir_roundtrip.py`
- Create: `tests/unit/test_ir_merge.py`
- Create: `tests/unit/test_architecture_dependencies.py`

- [x] 定义目标账本第 3.2 节全部 IR，未知扩展保存在 vendor extension 中。
- [x] 实现 deterministic merge、canonical identity、来源追踪和冲突 diagnostic。
- [x] 定义 Format/Provider/Host/Tool 四类 Protocol，不引用具体厂商模块。
- [x] 建立 adapter registry 和架构依赖测试。

验证：

```bash
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/unit -p 'test_ir_*.py'
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/unit -p 'test_architecture_dependencies.py'
```

Expected：IR round-trip 不丢字段；发现顺序随机化仍产生相同 hash；内核没有 provider-specific import。

#### 工作包 P1.0-C：ExecutionOutcome Fail-Closed

**目标：** 消除工具失败后模型文字仍使任务 PASS 的 fail-open。

**Files:**

- Create: `runtime/outcomes/model.py`
- Create: `runtime/outcomes/reducer.py`
- Create: `tests/unit/test_outcome_state_machine.py`
- Create: `tests/characterization/test_claimed_success_after_tool_error.py`
- Modify: `runtime/action_loop.py`
- Modify: `runtime/gates.py`

- [x] 先固定现有 `CLAIMED_SUCCESS + ERROR` 错误行为并观察测试失败。
- [x] 实现终态不变量、optional/recovered 规则、未知异常失败和取消传播。
- [ ] 让 gate、CLI、API 和 UI 只消费结构化 Outcome。

验证：

```bash
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/characterization -p 'test_claimed_success_after_tool_error.py'
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/unit -p 'test_outcome_state_machine.py'
```

Expected：必需工具失败时终态为 `FAILED`；状态机所有合法转换通过，非法转换被拒绝。

#### 工作包 P1.0-D：SQLite/WAL 和 20 会话基础

**目标：** 替换共享 JSON read-modify-write，提供事务、lease、恢复和 blob 引用。

**Files:**

- Create: `runtime/state/database.py`
- Create: `runtime/state/migrations.py`
- Create: `runtime/state/repository.py`
- Create: `runtime/state/blobs.py`
- Create: `runtime/state/leases.py`
- Create: `tests/integration/test_state_migration.py`
- Create: `tests/integration/test_state_recovery.py`
- Create: `tests/soak/test_twenty_sessions.py`
- Modify: `runtime/jobs.py`
- Modify: `runtime/session.py`

- [x] 设计 session/turn/item/event/tool/workflow/job/artifact/lease 表和 migration v1。
- [x] 使用事务、WAL、fencing token、heartbeat 和幂等事件保证单会话有序。
- [x] 把大 transcript、结果和附件迁移为 content-addressed blob。
- [x] 提供旧 JSON 一次性导入、校验、备份和回滚。
- [x] 执行固定 20 会话 workload：5 纯会话、5 工具、4 MCP、3 workflow、3 pause/resume/cancel。

验证：

```bash
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/integration -p 'test_state_migration.py'
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/integration -p 'test_state_recovery.py'
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/soak -p 'test_twenty_sessions.py'
```

Expected：2 小时测试重复 3 次；每 10 分钟 kill worker；损坏、串话、丢终态和重复副作用均为 0；RTO <= 60 秒。

**P1.0 Release Gate：** catalog 无漂移；状态词统一；fail-open 回归通过；SQLite integrity check
通过；固定 workload 达标；生成 `v0.2.0-internal` 安装包和 migration rollback evidence。

### P1.1 Claude/Codex 格式与混合组件

#### 工作包 P1.1-A：Claude Format Adapter

**Files:**

- Create: `runtime/adapters/formats/claude.py`
- Create: `tests/differential/test_claude_format.py`
- Create: `tests/fixtures/claude/2.1.177/`
- Migrate from: `runtime/loaders.py`, `runtime/plugins.py`, `runtime/hooks.py`, `runtime/prompts.py`

- [ ] 覆盖 Skill、Command、Agent、Plugin、Hook、MCP config 和 scope/precedence。
- [ ] 覆盖动态上下文、`context: fork`、supporting files、Workflow、Monitor、Channel 和 Goal 声明。
- [ ] 对目标版本每个公开字段产生 SUPPORTED/DEGRADED/UNSUPPORTED 状态。
- [ ] 运行真实 Claude Code 黑盒差分，保存输入 fixture 和规范化 trace。

#### 工作包 P1.1-B：Codex Format Adapter

**Files:**

- Create: `runtime/adapters/formats/codex.py`
- Create: `tests/differential/test_codex_format.py`
- Create: `tests/fixtures/codex/0.142.4/`
- Migrate from: `runtime/capabilities.py`, `runtime/plugins.py`, `runtime/hooks.py`

- [ ] 覆盖 `SKILL.md`、`agents/openai.yaml`、AGENTS.md、config/profile/requirements。
- [ ] 覆盖 `.codex-plugin/plugin.json`、apps、MCP、Hook 和 marketplace 生命周期。
- [ ] 稳定 schema 和 experimental schema 分别建档；实验接口不得标成稳定支持。
- [ ] 与 app-server skills/plugins/hooks/config 返回值做差分。

#### 工作包 P1.1-C：混合组件编译

**Files:**

- Create: `runtime/ir/component_graph.py`
- Create: `runtime/services/discovery.py`
- Create: `runtime/services/execution_planner.py`
- Create: `tests/contract/test_mixed_component.py`

- [ ] 合并 Claude/Codex/runtime 声明，互补字段取并集，同 identity 去重。
- [ ] model、effort、namespace、hook 和 invocation policy 冲突产生稳定 diagnostic。
- [ ] 生成 NATIVE/RUNTIME/DEGRADED execution plan，并固定 session component snapshot。

统一验证：

```bash
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/differential
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/contract -p 'test_mixed_component.py'
```

Expected：Claude、Codex 和 mixed fixture 全绿；公开字段 100% 有状态；无静默 first-wins。

**P1.1 Release Gate：** 产生 `v0.3.0-internal`；现有 Skill 回归无丢失；Codex App 和 Claude
Code 都能发现同一 mixed Skill，并得到等价能力集合。

### P1.2 原生 Provider、Host 和连续会话

#### 工作包 P1.2-A：Provider Core、OpenAI 和 Anthropic

**Files:**

- Create: `runtime/adapters/providers/base.py`
- Create: `runtime/adapters/providers/openai_responses.py`
- Create: `runtime/adapters/providers/anthropic_messages.py`
- Create: `tests/contract/providers/test_provider_contract.py`
- Create: `tests/integration/providers/test_openai_live.py`
- Create: `tests/integration/providers/test_anthropic_live.py`

- [ ] 实现 capability negotiation、stream、tool call、structured output、多模态、usage、cancel 和 error taxonomy。
- [ ] 录制可脱敏回放 fixture，并把真实 API smoke 设为 release gate。
- [ ] 能力不足在调用前失败或显式降级，不在运行中随机丢字段。

#### 工作包 P1.2-B：Codex、Claude 和 Standalone Host

**Files:**

- Create: `runtime/adapters/hosts/codex_app_server.py`
- Create: `runtime/adapters/hosts/claude_code.py`
- Create: `runtime/adapters/hosts/standalone.py`
- Create: `tests/contract/hosts/test_host_contract.py`
- Create: `tests/integration/hosts/test_codex_continuity.py`
- Create: `tests/integration/hosts/test_claude_continuity.py`

- [ ] 映射 thread/session/turn/item、goal、collaboration、approval、plan/review 和 token usage。
- [ ] 实现 start/resume/fork/compact/rollback/archive、steer/interrupt 和 pending question。
- [ ] resume 固定 provider、组件、工具、模式和待审批状态，显式迁移除外。

验证：

```bash
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/contract/providers
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/contract/hosts
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/integration/hosts
```

Expected：三个 host 完成相同 10 轮 corpus；进程重启可继续；fork 不污染父会话；除首轮外无 CLI 冷启动和完整历史重发。

**P1.2 Release Gate：** 产生 `v0.4.0-internal`；OpenAI/Anthropic live smoke 通过；10 轮重复
输入 token 至少下降 50%，语义 corpus 通过率不下降。

### P1.3 MCP、ToolProvider 和高阶执行机制

#### 工作包 P1.3-A：MCP 完整协议

**Files:**

- Split: `runtime/mcp.py` -> `runtime/adapters/tools/mcp/`
- Create: `tests/contract/mcp/test_mcp_conformance.py`
- Create: `tests/integration/mcp/test_mcp_recovery.py`

- [ ] 按冻结版本实现 initialize、tools、resources、prompts、elicitation、sampling、roots、completion 和 tasks。
- [ ] 实现 progress/cancel、logging、notifications、OAuth、健康、退避重连和进程监督。
- [ ] 标准 transport 与 runtime extension 分开建档；协议协商决定实际能力。

#### 工作包 P1.3-B：ToolProvider 和 Browser/Computer

**Files:**

- Create: `runtime/adapters/tools/base.py`
- Create: `runtime/adapters/tools/runtime_tools.py`
- Create: `runtime/adapters/tools/browser.py`
- Create: `runtime/adapters/tools/computer.py`
- Create: `tests/contract/tools/test_tool_provider.py`
- Create: `tests/integration/tools/test_browser_computer.py`

- [ ] 统一 file/shell/web/LSP/browser/computer 的 schema、stream、timeout、cancel、artifact 和 Outcome。
- [ ] Browser 与 Computer Use 分开协商，一期各完成一个参考后端。
- [ ] 每个 GUI 操作保存观察、动作和截图 artifact，重启后能恢复或明确失败。

#### 工作包 P1.3-C：Workflow、Teams、Goal 和后台事件

**Files:**

- Create: `runtime/orchestration/workflows.py`
- Create: `runtime/orchestration/agents.py`
- Create: `runtime/orchestration/teams.py`
- Create: `runtime/orchestration/goals.py`
- Create: `runtime/orchestration/monitors.py`
- Create: `runtime/orchestration/channels.py`
- Create: `runtime/orchestration/automations.py`
- Create: `tests/integration/orchestration/`

- [ ] 实现 Workflow DAG、branch、parallel、phase、cache、async 和节点级 resume。
- [ ] 实现 child thread、Team 成员/消息/ownership/handoff/interrupt 生命周期。
- [ ] 实现 Goal 完成条件、预算、deadline、blocker 和 Claude/Codex 映射。
- [ ] 实现真实后台 Monitor，stdout 每行成为持久事件并支持 TaskStop。
- [ ] 实现 Channel identity/pairing/attachment/offset/dedup/ack/replay 和 Automation schedule。

验证：

```bash
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/contract/mcp
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/integration/orchestration
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/integration/tools -p 'test_browser_computer.py'
```

Expected：每类机制至少一个真实 E2E；daemon kill/restart 后恢复；失败传播、取消、重复事件和乱序事件无错误终态。

**P1.3 Release Gate：** 产生 `v0.5.0-internal`；Claude Workflow/Monitor/Channel 和 Codex
goal/collaboration/automation 差分通过；状态文件近似实现不再被标成支持。

### P1.4 反向调用、性能和生产发布

#### 工作包 P1.4-A：Runtime MCP 与双向宿主插件

**Files:**

- Create: `runtime/services/runtime_mcp_server.py`
- Create: `integrations/codex-runtime-plugin/`
- Create: `integrations/claude-runtime-plugin/`
- Create: `tests/e2e/test_codex_runtime_bridge.py`
- Create: `tests/e2e/test_claude_runtime_bridge.py`

- [ ] 暴露 discovery/compatibility/start/continue/answer/events/cancel/artifacts。
- [ ] 支持后台问题、进度、Workflow/Monitor/Channel 事件和最终结果回原 thread。
- [ ] 使用 routing lineage 和最大深度阻止递归调用。

#### 工作包 P1.4-B：性能、上下文和 RTK 评估

**Files:**

- Create: `benchmarks/corpus/`
- Create: `benchmarks/run_runtime_benchmark.py`
- Create: `runtime/services/context_assembler.py`
- Create: `runtime/services/result_compression.py`

- [ ] 冻结启动、turn p50/p95、token、内存、事件吞吐和状态大小 SLO。
- [ ] 实现增量 context、compaction、blob 引用、分页和 backpressure。
- [ ] 对 RTK 类压缩器做 A/B；只有节省 token 且语义 corpus 不回退时才默认启用。

#### 工作包 P1.4-C：macOS 产品化

**Files:**

- Create: `runtime/services/doctor.py`
- Create: `docs/operations/`
- Create: `tests/release/test_package_install.py`
- Create: `tests/release/test_upgrade_rollback.py`
- Modify: `runtime/universal_cli.py`
- Modify: `codex-skill-runtime-ui/backend/server.py`

- [ ] 收敛单一 CLI/public API，UI/CLI/host 使用同一 service 和 repository。
- [ ] 完成 package、schema upgrade/rollback、doctor、retention、capacity alert 和运维 runbook。
- [ ] macOS clean checkout、独立 root 和业务 suite 全绿；Linux/Windows、wheel/install 和多 Python
  验证保留为后续兼容阶段。

验证：

```bash
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/e2e
python3 codex_skill_runtime_tool/benchmarks/run_runtime_benchmark.py --compare-baseline
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/release
```

Expected：Codex App 可调用 runtime 执行 Claude Skill 并在同 thread 完成 question/progress/result round-trip；Claude 方向对称；macOS business gate 全绿。

**P1.4/一期 Release Gate：** 发布首个可信内容环境生产版本 `v1.0.0`；冻结的 Claude/Codex、
OpenAI/Anthropic、MCP 能力全部达到 catalog 声明；20 会话、性能、迁移、回滚和运维演练通过。

## 4. 第二期：DeepSeek + GLM

第二期只扩展 Provider 和厂商专有 Tool Provider，不复制 Session、Workflow、Team 或状态内核。

| 目标编号 | 主工作包 |
|---|---|
| `P2-01` | `P2-A` DeepSeek 原生能力 |
| `P2-02` | `P2-B` GLM 原生能力 |
| `P2-03` | `P2-C` 四 Provider 联合验收 |

### 工作包 P2-A：DeepSeek 原生能力

**Files:**

- Create: `runtime/adapters/providers/deepseek.py`
- Create: `capabilities/versions/deepseek-phase2-baseline.yaml`
- Create: `tests/contract/providers/test_deepseek_contract.py`
- Create: `tests/integration/providers/test_deepseek_live.py`

- [ ] 在 Plan 时把目标版本替换为正式版本号并冻结官方 API 文档快照。
- [ ] 分配鉴权/错误、stream、reasoning、tools、structured、context/cache、usage、multimodal、FIM 独立能力 ID。
- [ ] 实现兼容接口与原生接口协商；专有能力缺失时自动选择原生路径或失败。

### 工作包 P2-B：GLM 原生能力

**Files:**

- Create: `runtime/adapters/providers/glm.py`
- Create: `runtime/adapters/tools/glm_native.py`
- Create: `capabilities/versions/glm-phase2-baseline.yaml`
- Create: `tests/contract/providers/test_glm_contract.py`
- Create: `tests/integration/providers/test_glm_live.py`

- [ ] 在 Plan 时冻结正式 API 版本和模型目录。
- [ ] 分配鉴权/错误、stream、reasoning、tools、structured、cache、usage、多模态、搜索、知识库、文件和异步 agent 独立 ID。
- [ ] 将厂商事件映射到 RuntimeEvent，保留 vendor extension。

### 工作包 P2-C：四 Provider 联合验收

- [ ] 同一厂商中立 Workflow 在 OpenAI、Anthropic、DeepSeek、GLM 上通过。
- [ ] 混合 Skill 声明专有能力和通用 fallback，router 选择符合预期。
- [ ] 执行 20 会话混合 Provider soak、429/5xx、流中断、cancel 和 resume migration。

验证：

```bash
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/contract/providers
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/integration/providers
python3 -m unittest discover -s codex_skill_runtime_tool/codex-skill-runtime-core/tests/soak -p 'test_mixed_providers.py'
```

**第二期 Release Gate：** 发布 `v2.0.0`；DeepSeek/GLM 所有冻结原子能力有明确状态；live gate
和四 Provider soak 通过；一期能力无回归。

## 5. 第三期：其他厂商与生态

### 工作包 P3-A：Provider Onboarding Kit

**Files:**

- Create: `runtime/adapters/providers/conformance.py`
- Create: `scripts/scaffold_provider_adapter.py`
- Create: `docs/provider-onboarding.md`

- [ ] 固化新 Provider 必需的 capability inventory、contract、record/replay、live、错误注入和 soak 模板。
- [ ] 候选顺序在二期 Close 时按需求和 API 稳定性冻结：Gemini、Qwen、Kimi、豆包、MiniMax、本地推理。
- [ ] 每个厂商独立 change 和 release；禁止修改内核状态机来适配单一厂商。

### 工作包 P3-B：Channel、Computer Use 和 Marketplace 生态

**Files:**

- Create: `runtime/adapters/tools/channels/`
- Create: `runtime/adapters/tools/computer_backends/`
- Create: `runtime/services/marketplace.py`
- Create: `tests/contract/ecosystem/`

- [ ] 扩展具体消息/告警 Channel connector，并复用 identity/offset/dedup 合同。
- [ ] 扩展 Computer Use 后端，并复用 observation/action/artifact 合同。
- [ ] 完成 marketplace 查询、安装、升级、回滚、依赖和兼容诊断。

### 工作包 P3-C：长期兼容运营

- [ ] 每个季度重新冻结厂商格式和 API 版本，生成 compatibility delta。
- [ ] 上游删除或改变能力时标记 DEPRECATED/BLOCKED_BY_UPSTREAM，并提供迁移或 fallback。
- [ ] release evidence 自动生成公开兼容矩阵，不沿用历史绿灯。

**第三期 Release Gate：** 每个新增 adapter 独立通过 conformance、live、resume、故障注入和
20 会话混合 soak；execution kernel 无厂商条件分支增长。

## 6. 三阶段全局完成标准

| 维度 | 一期 | 二期 | 三期 |
|---|---|---|---|
| 格式 | Claude/Codex 冻结版本 | 无回归 | 新生态按版本档案接入 |
| Provider | OpenAI/Anthropic | DeepSeek/GLM | 选定其他厂商和本地推理 |
| Host | Codex/Claude/Standalone | 复用一期 | 新宿主按需适配 |
| 会话 | 10 轮、恢复、分叉、取消 | 跨 Provider 一致 | 新 adapter 不改变语义 |
| 并发 | 20 会话固定 workload | 四 Provider 混合 | 多生态混合 |
| 产品 | 可信环境 `v1.0.0` | `v2.0.0` | adapter 独立版本发布 |

任何阶段存在未声明降级、必测 SKIP、状态源漂移、真实集成缺失或 evidence 不完整时，不得关闭。

## 7. 第一项执行任务

第一项只执行 `P1.0-A Capability Catalog`，创建：

```text
openspec/changes/p1-0-capability-governance/
  proposal.md
  design.md
  tasks.md
  evidence.md
```

该 change 关闭前不开始大规模 runtime 重构。它必须先交付正确的 Codex `agents/openai.yaml`
格式、版本稳定性分类、统一状态字典、catalog schema、158 项迁移、生成器和一致性 lint。
