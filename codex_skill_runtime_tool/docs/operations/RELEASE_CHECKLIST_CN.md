# 一期发布清单

- [x] OpenSpec `--all --strict` 通过，活动 change evidence 完整。
- [x] macOS business gate 的 unit/contract/integration/characterization/e2e 显式发现均非零且通过。
- [x] differential 使用冻结 Codex/Claude 版本通过。
- [x] 20-session soak 和 benchmark 通过冻结门槛。
- [x] macOS source runtime 的 public API、CLI、Runtime MCP smoke 通过。
- [x] v15→v16 migration、备份恢复和重新升级 rehearsal 通过。
- [x] detached worker 跨 stdio server 退出、lease replay、fencing、跨进程取消和单一 terminal 通过。
- [x] Claude plugin strict validator 与两份 Skill validator 通过；Codex 0.142.4 无 plugin validate
  命令，Codex bundle 使用 manifest/adapter/Runtime MCP E2E 门禁。
- [ ] 兼容性后续：macOS、Linux、Windows 的 Python 3.9/3.12 CI、wheel 安装和 portability 工件。
- [ ] OpenAI/Anthropic live provider gate 具备凭据并通过；不得用 OAuth host smoke 替代。
- [x] Codex App/Claude Code 真实用户 thread 反向调用与宿主 UI MCP App 有当前 E2E 证据。
- [x] Codex 原生 Automation 调度和官方 Claude fakechat Channel 主机门禁通过。
- [x] doctor 无 FAIL，WARN 已记录接受人和原因。
- [x] capability catalog、生成页面、release notes 和运维手册一致。
- [x] 可信内容环境限制已写入发布说明。
- [x] 独立 root 的 source/fallback inspect 等价。
- [ ] `phase-exit --phase P1` 无 blocker；当前仅剩 4 个 official provider live 门禁。
