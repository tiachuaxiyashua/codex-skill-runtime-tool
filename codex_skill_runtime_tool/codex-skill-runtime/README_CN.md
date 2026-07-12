# Universal Agent Runtime 兼容入口

本目录保留旧 `codex-skill-runtime` Python 入口，用于兼容现有脚本。当前推荐从
`codex_skill_runtime_tool/skill-runtime.py` 或 core CLI 启动。

产品目标、阶段状态和验收方式见：

- `../docs/UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md`
- `../README.md`

## 当前定位

这个入口仍会启动 Codex CLI 子进程，并加载现有 Claude Code 风格 Skill/command/agent/plugin/
hook/MCP。它不是模型无关 provider，也不代表已经完整兼容 Claude Code 或 Codex。

## 常用命令

```bash
python3 -B codex_skill_runtime_tool/skill-runtime.py \
  --runtime-env codex_skill_runtime_tool/config/skill-runtime.env inspect
```

```bash
python3 -B codex_skill_runtime_tool/skill-runtime.py \
  --runtime-env codex_skill_runtime_tool/config/skill-runtime.env \
  run /<namespace>:<skill> "<arguments>"
```

```bash
python3 -B codex_skill_runtime_tool/skill-runtime.py \
  --runtime-env codex_skill_runtime_tool/config/skill-runtime.env ui
```

完整配置字段见 `../config/README_CN.md`。当前状态和产物默认写入
`../.skill-runtime/`，被加载的 Skill 仓库不应保存 runtime 自身状态。

## 兼容说明

- 旧脚本和命令名称暂时保留，后续统一入口由 `P1-12` 决定。
- 当前 strict action loop 是历史兼容机制，不是最终 provider/host adapter 设计。
- 当前 resume 是 transcript 重建近似，不是原生连续会话。
- 当前仅适用于运行内容可信的本机或受控环境。
