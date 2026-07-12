"""Stable declarations and records for Runtime IR v1."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, Dict, Mapping, Optional, Tuple


IR_SCHEMA_VERSION = "runtime-ir/v1"
JsonMap = Mapping[str, Any]


@dataclass(frozen=True)
class ComponentSource:
    format: str
    file: str
    scope: str
    version: str
    priority: int = 0
    enabled: bool = True
    extensions: JsonMap = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": self.format,
            "file": self.file,
            "scope": self.scope,
            "version": self.version,
            "priority": self.priority,
            "enabled": self.enabled,
            "extensions": dict(self.extensions),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ComponentSource":
        expected = {"format", "file", "scope", "version", "priority", "enabled", "extensions"}
        unknown = set(value) - expected
        if unknown:
            raise ValueError(f"unknown ComponentSource field(s): {', '.join(sorted(unknown))}")
        return cls(
            format=str(value["format"]),
            file=str(value["file"]),
            scope=str(value["scope"]),
            version=str(value["version"]),
            priority=int(value.get("priority", 0)),
            enabled=bool(value.get("enabled", True)),
            extensions=dict(value.get("extensions", {})),
        )


@dataclass(frozen=True)
class IRObject:
    """Common identity, provenance, and extension envelope."""

    KIND: ClassVar[str] = "object"

    name: str = ""
    namespace: str = "default"
    attributes: JsonMap = field(default_factory=dict)
    sources: Tuple[ComponentSource, ...] = ()
    extensions: JsonMap = field(default_factory=dict)
    schema_version: str = IR_SCHEMA_VERSION


@dataclass(frozen=True)
class WorkflowSpec(IRObject):
    KIND: ClassVar[str] = "workflow"
    instructions: str = ""
    parameters: JsonMap = field(default_factory=dict)
    graph: Optional[JsonMap] = None
    invocation_policy: JsonMap = field(default_factory=dict)
    recovery_policy: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class WorkflowGraph(IRObject):
    KIND: ClassVar[str] = "workflow_graph"
    nodes: Tuple[JsonMap, ...] = ()
    edges: Tuple[JsonMap, ...] = ()
    branches: Tuple[JsonMap, ...] = ()
    parallelism: int = 1
    cache_policy: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class AgentSpec(IRObject):
    KIND: ClassVar[str] = "agent"
    instructions: str = ""
    model_requirement: JsonMap = field(default_factory=dict)
    tools: Tuple[str, ...] = ()
    skills: Tuple[str, ...] = ()
    memory: JsonMap = field(default_factory=dict)
    mcp_servers: Tuple[str, ...] = ()
    lifecycle: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class TeamSpec(IRObject):
    KIND: ClassVar[str] = "team"
    lead: str = ""
    members: Tuple[str, ...] = ()
    shared_tasks: Tuple[JsonMap, ...] = ()
    messaging: JsonMap = field(default_factory=dict)
    ownership: JsonMap = field(default_factory=dict)
    lifecycle: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class GoalSpec(IRObject):
    KIND: ClassVar[str] = "goal"
    objective: str = ""
    completion_conditions: Tuple[JsonMap, ...] = ()
    budget: JsonMap = field(default_factory=dict)
    deadline: Optional[str] = None
    blocker_policy: JsonMap = field(default_factory=dict)
    stop_policy: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class MonitorSpec(IRObject):
    KIND: ClassVar[str] = "monitor"
    command: Tuple[str, ...] = ()
    cwd: Optional[str] = None
    environment: JsonMap = field(default_factory=dict)
    timeout_seconds: Optional[float] = None
    persistent: bool = False
    stop_conditions: Tuple[JsonMap, ...] = ()


@dataclass(frozen=True)
class ChannelSpec(IRObject):
    KIND: ClassVar[str] = "channel"
    identity: JsonMap = field(default_factory=dict)
    pairing: JsonMap = field(default_factory=dict)
    offset_policy: JsonMap = field(default_factory=dict)
    deduplication: JsonMap = field(default_factory=dict)
    attachments: JsonMap = field(default_factory=dict)
    routing: JsonMap = field(default_factory=dict)
    acknowledgement: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class AutomationSpec(IRObject):
    KIND: ClassVar[str] = "automation"
    trigger: JsonMap = field(default_factory=dict)
    timezone: str = "UTC"
    missed_run_policy: str = "skip"
    concurrency_policy: str = "forbid"
    workflow_ref: str = ""


@dataclass(frozen=True)
class PluginSpec(IRObject):
    KIND: ClassVar[str] = "plugin"
    version: str = ""
    components: Tuple[str, ...] = ()
    dependencies: Tuple[JsonMap, ...] = ()
    interfaces: Tuple[JsonMap, ...] = ()
    install_state: str = "unknown"
    capabilities: Tuple[str, ...] = ()


@dataclass(frozen=True)
class HookSpec(IRObject):
    KIND: ClassVar[str] = "hook"
    event: str = ""
    matcher: JsonMap = field(default_factory=dict)
    handler: JsonMap = field(default_factory=dict)
    timeout_seconds: Optional[float] = None
    decision_policy: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class ToolSpec(IRObject):
    KIND: ClassVar[str] = "tool"
    input_schema: JsonMap = field(default_factory=dict)
    output_schema: JsonMap = field(default_factory=dict)
    provider_ref: str = ""
    idempotency: str = "unknown"
    result_policy: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class ToolProviderSpec(IRObject):
    KIND: ClassVar[str] = "tool_provider"
    provider_type: str = "runtime"
    tools: Tuple[str, ...] = ()
    transport: JsonMap = field(default_factory=dict)
    capabilities: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ModelRequirement(IRObject):
    KIND: ClassVar[str] = "model_requirement"
    modalities: Tuple[str, ...] = ()
    tool_use: bool = False
    reasoning: JsonMap = field(default_factory=dict)
    minimum_context_tokens: int = 0
    required_capabilities: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ModelCapabilities(IRObject):
    KIND: ClassVar[str] = "model_capabilities"
    modalities: Tuple[str, ...] = ()
    tool_use: bool = False
    reasoning: JsonMap = field(default_factory=dict)
    context_tokens: int = 0
    capabilities: Tuple[str, ...] = ()


@dataclass(frozen=True)
class SessionSpec(IRObject):
    KIND: ClassVar[str] = "session"
    session_id: str = ""
    component_snapshot: Optional[str] = None
    provider_ref: Optional[str] = None
    host_ref: Optional[str] = None
    status: str = "created"


@dataclass(frozen=True)
class ThreadSpec(IRObject):
    KIND: ClassVar[str] = "thread"
    thread_id: str = ""
    session_id: str = ""
    parent_thread_id: Optional[str] = None
    status: str = "created"


@dataclass(frozen=True)
class TurnSpec(IRObject):
    KIND: ClassVar[str] = "turn"
    turn_id: str = ""
    thread_id: str = ""
    sequence: int = 0
    status: str = "created"


@dataclass(frozen=True)
class ItemSpec(IRObject):
    KIND: ClassVar[str] = "item"
    item_id: str = ""
    turn_id: str = ""
    item_type: str = "message"
    content: JsonMap = field(default_factory=dict)
    sequence: int = 0


@dataclass(frozen=True)
class RuntimeEvent(IRObject):
    KIND: ClassVar[str] = "runtime_event"
    event_id: str = ""
    event_type: str = ""
    aggregate_id: str = ""
    sequence: int = 0
    occurred_at: Optional[str] = None
    payload: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class ArtifactRecord(IRObject):
    KIND: ClassVar[str] = "artifact"
    uri: str = ""
    sha256: str = ""
    media_type: str = "application/octet-stream"
    size_bytes: int = 0
    provenance: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class EvidenceRecord(IRObject):
    KIND: ClassVar[str] = "evidence"
    evidence_type: str = ""
    artifact_refs: Tuple[str, ...] = ()
    verification_status: str = "unverified"
    verified_at: Optional[str] = None
    details: JsonMap = field(default_factory=dict)


@dataclass(frozen=True)
class ExecutionOutcomeSpec(IRObject):
    KIND: ClassVar[str] = "execution_outcome"
    status: str = "BLOCKED"
    reason: str = ""
    evidence_refs: Tuple[str, ...] = ()
    failed_step_ids: Tuple[str, ...] = ()
    degraded_capabilities: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CompatibilityReport(IRObject):
    KIND: ClassVar[str] = "compatibility_report"
    support_status: str = "MISSING"
    supported_capabilities: Tuple[str, ...] = ()
    missing_capabilities: Tuple[str, ...] = ()
    conflicts: Tuple[JsonMap, ...] = ()
    recommended_backend: Optional[str] = None


IR_TYPES = (
    WorkflowSpec, WorkflowGraph, AgentSpec, TeamSpec, GoalSpec, MonitorSpec, ChannelSpec,
    AutomationSpec, PluginSpec, HookSpec, ToolSpec, ToolProviderSpec, ModelRequirement,
    ModelCapabilities, SessionSpec, ThreadSpec, TurnSpec, ItemSpec, RuntimeEvent, ArtifactRecord,
    EvidenceRecord, ExecutionOutcomeSpec, CompatibilityReport,
)
TYPE_BY_KIND = {item.KIND: item for item in IR_TYPES}
