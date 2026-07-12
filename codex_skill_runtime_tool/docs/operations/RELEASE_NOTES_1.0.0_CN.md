# Universal Agent Runtime 1.0.0 发布候选说明

## 定位

`1.0.0` 是一期 Codex + Claude Code 可信内容环境的本地发布候选。它提供统一 IR、格式适配、
Provider/Host/Tool 端口、连续会话、MCP、Workflow/Team/Goal/Monitor/Channel、SQLite/WAL 状态、
Runtime-as-MCP、性能策略、doctor、retention 和安装回滚能力。

## 本候选已验证

- macOS 本机 hermetic release gate、Codex/Claude 版本差分、legacy `57/57` 和 20-session soak。
- Codex/Claude 对称 Runtime MCP bundle、插件/Skill validator 和 Claude fixture dry-run。
- 增量/预算上下文和大 ToolProvider 结果压缩已通过公开 service/adapter 合同验证。
- Runtime MCP 取消可按 bridge/runtime session 定向终止 Codex 子进程，并覆盖先取消、后启动竞态。
- 默认 CLI 与 Runtime MCP 共用 Host/Conversation/ToolProvider composition；同一 strict session 复用
  一个 native host conversation。
- schema v4 到 v16、detached durable worker、lease/fencing、v15 N-1 数据回滚，以及 clean venv
  CLI/public API/doctor/MCP smoke。
- direct/nested Agent 统一结构化执行、递归深度 fail-closed、隔离 transcript；确定性 SQLite state
  replay、能力保真的 provider routing、host capability snapshot、session migration/rollback、
  archive/restore/soft-delete 和 Channel 到活动 session 的幂等路由。
- schema v7-v16 提供事务 Plugin package/lifecycle、持久异步 Hook、Decision/Memory/Trace、Workflow
  cache、Large Result、单一 Outcome、Process Session、Team member 状态和 Checkpoint/Rollback。
- Command/Prompt/Agent Hook 已统一结果语义；Agent verifier 使用隔离子 session、超时取消、递归保护
  和 JSON fail-closed。Claude/Codex 混合声明继续按能力并集编译。
- 官方 Claude fakechat Channel MCP 已完成 push、持久化、去重和真实 reply 双向 E2E；Runtime stdio
  进程组关闭与 detached worker 终态/lease 原子提交均有回归合同。
- 最终 macOS 本地 release gate 为 316 项零失败；冻结 differential 33 项、20-session soak、legacy
  selftest 57 项零失败、benchmark、compileall、schema 16 wheel 和独立 root parity 均通过。

## 明确限制

- 仅适用于可信 Skill、插件、hook、MCP helper 和受控凭据；不提供不可信内容安全隔离。
- 后台 Runtime MCP 请求先持久化，再由 detached worker 执行；stdio server 退出后仍可完成，lease
  到期后按相同 bridge ID at-least-once 重试。任意 Skill 的外部副作用不保证 exactly-once，调用方
  应使用 bridge ID 做幂等控制。没有 v6 replay 数据的旧 v5 orphan 仍 fail-closed。
- 尚无六个 macOS/Linux/Windows 远端 CI 工件，以及 OpenAI/Anthropic 官方 live provider 证据。
  因此不得将本候选描述为跨平台生产 `10/10`。
- Legacy selftest 的完整合同依赖 `config/skill-runtime.env` 声明的 Skill repositories；仅把 core 目录
  当独立 root 会缺少项目 Skill。Hermetic 新测试不依赖该布局。
- 本地可执行与 host conformance 项已收口；`phase-exit` 仍保留 5 个外部门禁：`PRD-04`、
  `PRV-02`、`PRV-03`、`PRV-08`、`PRV-09`。它们覆盖远端三平台工件和官方 provider
  live/multimodal/reasoning 证据。故本候选是本地一期工程候选，不是一期正式 Close，也不得宣称
  生产 10/10。
- Legacy selftest 有 3 个显式 SKIP：外部 GitHub Skill 仓库、live strict target 和 live QA target；
  它们未用于提升 capability maturity。

## 回滚

停止 runtime 与 detached worker，备份 `runtime.db`、WAL/SHM、`blobs/` 和 plugin package store，
安装上一 schema wheel，并恢复该 wheel 对应的升级前数据库备份。不要让旧二进制写入新 schema
数据库。详细步骤见 `docs/operations/RUNBOOK_CN.md`。
