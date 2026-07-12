# Universal Agent Runtime 运维手册

## 支持边界

一期面向可信 Skill、可信插件和受控凭据环境。安全隔离与开放网络控制面不属于本发布范围。
Codex `0.142.4`、Claude Code `2.1.177` 和 MCP `2025-11-25` 是冻结兼容基线。

## 启动与诊断

```bash
skill-runtime \
  --target-workspace <workspace> \
  --skill-repo <repository> \
  --runtime-state-root <state-root> \
  doctor

skill-runtime \
  --target-workspace <workspace> \
  --skill-repo <repository> \
  --runtime-state-root <state-root> \
  runtime-mcp
```

Doctor 返回 `PASS/WARN/FAIL`。缺少 Codex 或 Claude host 是 `WARN`；数据库损坏、schema 不匹配、
状态目录不可写是 `FAIL`。发布自动化应把 `WARN` 作为需要人工确认的环境降级。

## 容量与保留

先执行 dry-run：

```bash
skill-runtime --runtime-state-root <state-root> retention --older-than-days 30 --dry-run
```

确认 session 和回收字节后，去掉 `--dry-run`。运行中、排队中、等待用户输入的 session 不会被
删除；仍被 artifact 引用的 blob 不会被回收。操作前备份 `runtime.db` 和 `blobs/`。

## 故障恢复

- MCP stdio 断线：只重放显式幂等请求；工具调用不自动重放。Runtime 创建的 stdio server 位于
  独立进程组，关闭会终止其后代并等待读取线程 EOF；外部自行创建进程时也应提供独立进程组。
- Monitor supervisor 重启：无法重新附着 stdout 的进程标记为 `LOST`，由上层策略重启。
- Automation 重启：未完成 run 标记为 `FAILED` 并释放 overlap claim。
- Runtime bridge worker 失败：schema v6 operation 保留原请求；lease 到期后以相同 bridge session ID
  重试，并写入新的 `worker_attempt`。恢复语义是 at-least-once，Skill 外部副作用应使用 bridge ID
  作为幂等键。session 终态、result event、operation `DONE` 和 fenced lease 删除在同一事务提交；
  观察到终态后不得再有该 worker 的状态尾写入。
- Runtime MCP 重启：detached worker 不依赖 stdio server 生命周期；仍存活且持续 heartbeat 的 worker
  不会被接管。lease 到期的 v6 operation 会重新排队。没有 v6 replay 数据的旧 v5 orphan 仍以
  `runtime_bridge_worker_lost` fail-closed。
- 跨进程取消：controller 先提交唯一 `CANCELLED` result；worker heartbeat 观察终态后调用其本地
  backend cancel。fencing 会拒绝旧 worker 的任何迟到事件、artifact 或 terminal。
- Plugin/Hook 恢复：schema v7 保存 immutable plugin package、lifecycle/authorization audit 和 async
  hook 输入；过期 hook lease 重新排队，取消或其他终态拒绝迟到 worker result。
- Decision/Memory/Trace/Cache/Result 恢复：schema v9-v12 保存决策、记忆、trace、Workflow cache 和
  large-result 索引；内容 blob 与 SQLite 必须作为一个备份单元恢复。
- Outcome/Process/Team/Checkpoint 恢复：schema v13-v16 保存唯一终态、交互进程、成员状态和文件
  checkpoint。回滚 checkpoint 前先停止相关 process session，避免恢复后迟到输出覆盖状态。
- SQLite 故障：停止新写入，备份 DB/WAL/SHM，执行 `PRAGMA integrity_check`，再从最近备份恢复。

## 发布与回滚

执行：

```bash
skill-runtime --root codex-skill-runtime-core release-gate
python3 benchmarks/run_runtime_benchmark.py --compare-baseline
```

升级前复制 `runtime.db`、WAL/SHM、`blobs/` 和 plugin package store。v5-v8 增加 Runtime MCP、
durable operation、Plugin/Async Hook 请求；v9-v12 增加 Decision/Memory/Trace/Cache/Large Result；
v13-v16 增加 Outcome、event version、Process Session、Team member 和 Checkpoint。

N-1 回滚时停止 runtime 与 detached worker，恢复升级前数据库备份，再安装上一 schema wheel并运行
doctor。上一 wheel doctor 通过后才可接受流量。禁止旧二进制直接打开已经迁移到更高 schema 的数据库。

## SLO 与告警

- Runtime MCP dispatch p95 < 50 ms。
- 1000-event page p95 < 100 ms。
- 10 轮重复输入下降 >= 50%。
- 压缩节省 >= 30%，语义 golden 100%。
- 20 会话无损坏、串话和重复终态。

任何门槛失败时停止发布；不得在 Close 阶段降低阈值。
