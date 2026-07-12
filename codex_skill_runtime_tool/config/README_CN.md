# Runtime 配置说明

本文描述当前 Codex CLI 子进程实现的配置方式，属于迁移期间的现行操作文档，不是最终的
多 provider 配置规范。目标配置模型由 `../docs/UNIVERSAL_AGENT_RUNTIME_TARGET_CN.md` 中的
`P1-05`、`P1-06` 和 `P1-12` 定义。

本工程只保留一个运行配置入口：

```text
codex_skill_runtime_tool\config\skill-runtime.env
```

真实 API key 放在：

```text
codex_skill_runtime_tool\config\codex_api_key.txt
```

不要把真实 API key 写进 git。

## 关键配置

```env
SKILL_RUNTIME_TARGET_WORKSPACE=...
SKILL_RUNTIME_SKILL_REPOS=...
SKILL_RUNTIME_NAMESPACES=...
SKILL_RUNTIME_STATE_ROOT=...
SKILL_RUNTIME_CODEX_HOME=...
CODEX_SKILL_RUNTIME_BARE=true
SKILL_RUNTIME_ENV_<NAME>=...
CODEX_BASE_URL=...
CODEX_API_KEY_FILE=...
```

含义：

- `SKILL_RUNTIME_TARGET_WORKSPACE`：Codex 真正工作的目录。
- `SKILL_RUNTIME_SKILL_REPOS`：要加载的 skill/plugin 仓库列表，使用 `;` 分隔。
- `SKILL_RUNTIME_NAMESPACES`：给 skill repo 绑定命名空间，例如 `ccgs=...;art=...`。
- `SKILL_RUNTIME_STATE_ROOT`：session、memory、job、plugin state 等 runtime 自己的状态目录。
- `SKILL_RUNTIME_CODEX_HOME`：隔离的 Codex 配置目录，避免污染本机其他 Codex 配置。
- `CODEX_SKILL_RUNTIME_BARE`：为 `true` 时不读取用户全局 `.claude` skills/settings，只读取目标工作区和显式 skill repo。
- `SKILL_RUNTIME_ENV_<NAME>`：注入 runtime 父进程的环境变量，供 plugin/skill 脚本读取，例如 `SKILL_RUNTIME_ENV_GODOT_EXE`。
- `CODEX_BASE_URL`：你的 Codex/OpenAI 兼容代理地址。
- `CODEX_API_KEY_FILE`：API key 文件路径。
- `SKILL_RUNTIME_QA_AUTO_PATTERNS`：`qa=auto` 时触发 QA 的可配置模式，格式是 `command:argument-glob`，使用 `;` 分隔。

## 内置变量

env 文件支持：

```text
${SKILL_RUNTIME_TOOL_ROOT}
${SKILL_RUNTIME_WORKSPACE_ROOT}
```

其中：

- `SKILL_RUNTIME_TOOL_ROOT` 是 `codex_skill_runtime_tool`。
- `SKILL_RUNTIME_WORKSPACE_ROOT` 是 `codex_skill_runtime_tool` 的父目录。

## Capability Registry 配置

外部服务不要写死进 runtime core。可以通过通用 capability 暴露：

```env
SKILL_RUNTIME_CAPABILITY_FORGE_ENDPOINT=http://127.0.0.1:7860
SKILL_RUNTIME_CAPABILITY_FORGE_KIND=image-generation-api
SKILL_RUNTIME_CAPABILITY_FORGE_STATUS=configured
SKILL_RUNTIME_CAPABILITY_FORGE_DESCRIPTION=Stability Matrix Forge or A1111-compatible backend exposed with --api.
```

也可以在 skill/plugin 仓库里放：

```text
.codex-skill-runtime\capabilities.json
```

或在 `.claude-plugin\plugin.json` 中写 `capabilities` 字段。

## 外部服务启动配置

runtime 启动时不会自动启动 Forge、ComfyUI 或其他素材/工具服务。需要时在 Web UI 的“外部服务”面板手动启动。

可通过通用 service registry 配置服务：

```env
SKILL_RUNTIME_SERVICES_JSON={"services":[{"id":"forge","label":"Forge / A1111","endpoint":"http://127.0.0.1:7860","health_url":"http://127.0.0.1:7860/sdapi/v1/options","start_cmd":"..."}]}
```

字段含义：

- `id`：服务唯一标识。
- `label`：UI 展示名称。
- `kind`：服务类型，只用于说明。
- `endpoint`：服务基础地址。
- `health_url`：健康检查地址。
- `start_cmd`：用户点击“启动”时执行的命令。

这套机制是通用的，不只服务于游戏开发。Forge、ComfyUI、TTS、数据库、本地 MCP 服务都可以按同一格式注册。

## 当前目录约定

runtime 自己产生的文件都在工程内：

```text
codex_skill_runtime_tool\.skill-runtime\
```

被加载的 skill 仓库是独立目录，例如：

```text
game_studio_source_code\Claude-Code-Game-Studios
art_pipeline_skill
audio_pipeline_skill
godot_tool_bridge_skill
```

这些目录是 skill/plugin，不是 runtime core。
