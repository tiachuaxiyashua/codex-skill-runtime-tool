from __future__ import annotations

import os
import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence

from runtime.adapters.formats import ClaudeFormatAdapter, CodexFormatAdapter
from runtime.adapters.hosts import (
    ClaudeCodeHostAdapter, CodexAppServerHostAdapter, StandaloneHostAdapter,
)
from runtime.adapters.hosts.claude_code import ClaudeStreamRunner
from runtime.adapters.hosts.claude_channel import ClaudeChannelBridge
from runtime.adapters.hosts.jsonrpc import LineJsonRpcClient
from runtime.adapters.providers import (
    AnthropicMessagesAdapter, OpenAIResponsesAdapter, ProviderCandidate, ProviderRouter,
)
from runtime.adapters.providers.transport import RetryingTransport, UrllibSseTransport
from runtime.adapters.tools.mcp.apps import McpAppsBridge
from runtime.adapters.tools.mcp.provider import McpToolProvider
from runtime.adapters.tools.computer import PlaywrightComputerToolProvider
from runtime.catalog.registry import AdapterRegistry
from runtime.services.conversations import ConversationService
from runtime.services.host_executor import HostConversationExecutor
from runtime.services.host_capabilities import HostCapabilityService
from runtime.services.session_lifecycle import SessionLifecycleService
from runtime.services.session_migration import SessionMigrationService
from runtime.services.async_hooks import AsyncHookService
from runtime.services.plugin_lifecycle import PluginLifecycleService
from runtime.services.plugin_packages import PluginPackageManager
from runtime.services.decision_inbox import DecisionInboxService
from runtime.services.approvals import ApprovalService
from runtime.services.memory_scopes import MemoryScopeService
from runtime.services.observability import ObservabilityService
from runtime.services.session_entities import SessionEntityService
from runtime.services.context_catalog import ContextCatalog
from runtime.services.large_results import LargeResultStore
from runtime.services.execution_outcomes import ExecutionBoundary, OutcomeSurfaceService
from runtime.services.process_sessions import ProcessSessionService
from runtime.services.model_catalog import ModelCapabilityCatalog
from runtime.services.checkpoints import CheckpointService
from runtime.services.workspace_dependencies import WorkspaceDependencyResolver
from runtime.services.tool_execution import RegistryToolExecutor
from runtime.orchestration.channels import ChannelService
from runtime.state.database import StateDatabase


class LazyCodexRpc:
    def __init__(self, command: Sequence[str], *, cwd: Path, env: Mapping[str, str],
                 timeout_seconds: float = 120.0) -> None:
        self.command = tuple(command)
        self.cwd = str(cwd)
        self.env = dict(env)
        self.timeout_seconds = timeout_seconds
        self._lock = threading.RLock()
        self._client = None

    def request(self, method, params):
        return self._get().request(method, params)

    def wait_notification(self, method, *, timeout_seconds=None, predicate=None):
        return self._get().wait_notification(method, timeout_seconds=timeout_seconds, predicate=predicate)

    def drain_notifications(self, predicate=None):
        return self._get().drain_notifications(predicate=predicate)

    def close(self) -> None:
        with self._lock:
            client, self._client = self._client, None
        if client is not None:
            client.close()

    def _get(self):
        with self._lock:
            if self._client is None:
                client = LineJsonRpcClient(
                    self.command, timeout_seconds=self.timeout_seconds,
                    cwd=self.cwd, env=self.env,
                )
                client.request("initialize", {
                    "clientInfo": {"name": "universal-agent-runtime", "version": "1.0.0"},
                })
                self._client = client
            return self._client


@dataclass
class RuntimeComposition:
    adapters: AdapterRegistry
    conversations: ConversationService
    model_executor: HostConversationExecutor
    wrap_tool_executor: Callable[[object], RegistryToolExecutor]
    close: Callable[[], None]
    provider_router: ProviderRouter = None
    provider_candidates: tuple[ProviderCandidate, ...] = ()
    host_capabilities: HostCapabilityService = None
    session_migrations: SessionMigrationService = None
    session_lifecycle: SessionLifecycleService = None
    plugin_lifecycle: PluginLifecycleService = None
    async_hooks: AsyncHookService = None
    mcp_apps: McpAppsBridge = None
    mcp_tool_provider: Callable[[object], McpToolProvider] = None
    plugin_packages: PluginPackageManager = None
    async_hook_launcher: Callable[[str], None] = None
    decision_inbox: DecisionInboxService = None
    approvals: ApprovalService = None
    memory_scopes: MemoryScopeService = None
    observability: ObservabilityService = None
    session_entities: SessionEntityService = None
    context_catalog: ContextCatalog = None
    large_results: LargeResultStore = None
    execution_boundary: ExecutionBoundary = None
    outcome_surfaces: OutcomeSurfaceService = None
    process_sessions: ProcessSessionService = None
    model_catalog: ModelCapabilityCatalog = None
    checkpoints: CheckpointService = None
    workspace_dependencies: WorkspaceDependencyResolver = None
    computer_tool_provider: Callable[[str], PlaywrightComputerToolProvider] = None
    channels: ChannelService = None
    channel_bridge: Callable[[object, str], ClaudeChannelBridge] = None


def build_runtime_composition(*, workspace: Path, state_root: Path, host_name: str,
                              model: str, codex_executable: str = "codex",
                              codex_env: Mapping[str, str] = None,
                              codex_config: Sequence[str] = (),
                              codex_global_args: Sequence[str] = (),
                              codex_profile: str = None,
                              claude_executable: str = "claude",
                              async_hook_launcher: Callable[[str], None] = None,
                              recover_async_hooks: bool = True) -> RuntimeComposition:
    workspace = Path(workspace).resolve()
    state_root = Path(state_root).resolve()
    env = {**os.environ, **dict(codex_env or {})}
    transport = RetryingTransport(UrllibSseTransport())
    openai = OpenAIResponsesAdapter(transport=transport, api_key=env.get("OPENAI_API_KEY", ""),
                                    base_url=env.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    anthropic = AnthropicMessagesAdapter(transport=transport, api_key=env.get("ANTHROPIC_API_KEY", ""),
                                         base_url=env.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com/v1"))
    adapters = AdapterRegistry()
    for adapter in (ClaudeFormatAdapter(), CodexFormatAdapter(), openai, anthropic):
        adapters.register(adapter)

    close = lambda: None
    if host_name == "codex-app-server":
        timeout_seconds = _positive_float(env.get("SKILL_RUNTIME_CODEX_TIMEOUT_SECONDS"), 300.0)
        command = [codex_executable, *codex_global_args]
        if codex_profile:
            command.extend(["--profile", codex_profile])
        for value in codex_config:
            command.extend(["--config", str(value)])
        command.extend(["app-server", "--stdio"])
        rpc = LazyCodexRpc(command, cwd=workspace, env=env, timeout_seconds=timeout_seconds)
        host = CodexAppServerHostAdapter(
            rpc=rpc, wait_for_completion=True, timeout_seconds=timeout_seconds,
        )
        provider_name = "openai-responses"
        host_configuration = {"cwd": str(workspace), "approval_policy": "never", "sandbox": "read-only"}
        close = rpc.close
    elif host_name == "claude-code":
        host = ClaudeCodeHostAdapter(executable=claude_executable, runner=ClaudeStreamRunner())
        provider_name = "anthropic-messages"
        host_configuration = {"cwd": str(workspace), "permission_mode": "dontAsk"}
    elif host_name == "standalone-openai":
        host = StandaloneHostAdapter(provider=openai, model=model)
        provider_name = "openai-responses"
        host_configuration = {"cwd": str(workspace)}
    elif host_name == "standalone-anthropic":
        host = StandaloneHostAdapter(provider=anthropic, model=model)
        provider_name = "anthropic-messages"
        host_configuration = {"cwd": str(workspace)}
    else:
        raise ValueError(f"unsupported runtime host: {host_name}")
    adapters.register(host)
    database = StateDatabase(state_root)
    conversations = ConversationService(database, {host_name: host})
    observability = ObservabilityService(database)
    session_entities = SessionEntityService(database)
    context_catalog = ContextCatalog()
    large_results = LargeResultStore(state_root, database)
    execution_boundary = ExecutionBoundary(database)
    outcome_surfaces = OutcomeSurfaceService(database)
    process_sessions = ProcessSessionService(database)
    checkpoints = CheckpointService(database)
    model_catalog = ModelCapabilityCatalog(version="phase1-2026-07-12")
    workspace_dependencies = WorkspaceDependencyResolver(env=env)
    catalog_model = model or "<host-default>"
    for provider_name, adapter in (("openai-responses", openai), ("anthropic-messages", anthropic)):
        capabilities = adapter.capabilities(catalog_model)
        model_catalog.register(
            provider_name, catalog_model, capabilities=capabilities.capabilities,
            context_tokens=capabilities.context_tokens, modalities=capabilities.modalities,
        )
    context_window = _configured_context_window(env, codex_config)
    executor = HostConversationExecutor(
        conversations, host_name=host_name, provider_name=provider_name, model=model,
        host_configuration=host_configuration, process_env=env, observability=observability,
        context_window=context_window,
    )
    provider_router = ProviderRouter()
    provider_candidates = (
        ProviderCandidate(
            "openai-responses", openai.capabilities(model).capabilities, 1.0, 1.0,
            available=bool(openai.api_key),
        ),
        ProviderCandidate(
            "anthropic-messages", anthropic.capabilities(model).capabilities, 1.0, 1.0,
            available=bool(anthropic.api_key),
        ),
    )
    host_values = host.capabilities().capabilities
    mcp_apps = McpAppsBridge(ui_capable=bool(host_values.intersection({"apps", "ui", "mcp_apps"})))
    plugin_lifecycle = PluginLifecycleService(database)
    async_hooks = AsyncHookService(database)
    decision_inbox = DecisionInboxService(database)
    approvals = ApprovalService(database)
    channels = ChannelService(database)
    memory_scopes = MemoryScopeService(database)
    if recover_async_hooks and async_hook_launcher is not None:
        for run_id in async_hooks.recover_launches():
            async_hook_launcher(run_id)
    return RuntimeComposition(
        adapters=adapters,
        conversations=conversations,
        model_executor=executor,
        wrap_tool_executor=lambda legacy: RegistryToolExecutor(legacy, observability=observability),
        close=close,
        provider_router=provider_router,
        provider_candidates=provider_candidates,
        host_capabilities=HostCapabilityService({host_name: host}, provider_router=provider_router),
        session_migrations=SessionMigrationService(database),
        session_lifecycle=SessionLifecycleService(database),
        plugin_lifecycle=plugin_lifecycle,
        async_hooks=async_hooks,
        mcp_apps=mcp_apps,
        mcp_tool_provider=lambda session: McpToolProvider(session, apps=mcp_apps),
        plugin_packages=PluginPackageManager(database, state_root, lifecycle=plugin_lifecycle),
        async_hook_launcher=async_hook_launcher,
        decision_inbox=decision_inbox,
        approvals=approvals,
        channels=channels,
        channel_bridge=lambda session, channel_id: ClaudeChannelBridge(
            session, channels, channel_id,
        ),
        memory_scopes=memory_scopes,
        observability=observability,
        session_entities=session_entities,
        context_catalog=context_catalog,
        large_results=large_results,
        execution_boundary=execution_boundary,
        outcome_surfaces=outcome_surfaces,
        process_sessions=process_sessions,
        model_catalog=model_catalog,
        checkpoints=checkpoints,
        workspace_dependencies=workspace_dependencies,
        computer_tool_provider=lambda session_id="default": PlaywrightComputerToolProvider(
            state_root / "computer" / hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()[:16],
            resolver=workspace_dependencies,
        ),
    )


def _positive_float(value: str, default: float) -> float:
    try:
        parsed = float(value) if value is not None and str(value).strip() else default
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _configured_context_window(env: Mapping[str, str], codex_config: Sequence[str]) -> int:
    raw = str(env.get("SKILL_RUNTIME_MODEL_CONTEXT_WINDOW") or "").strip()
    if not raw:
        for override in reversed(tuple(codex_config)):
            key, separator, value = str(override).partition("=")
            if separator and key.strip() == "model_context_window":
                raw = value.strip().strip('"').strip("'")
                break
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"invalid model context window: {raw!r}") from exc
    if value <= 0:
        raise ValueError("model context window must be positive")
    return value
