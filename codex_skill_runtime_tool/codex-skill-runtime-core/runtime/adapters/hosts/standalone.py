from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any, Mapping

from runtime.adapters.ports import AdapterCategory, AdapterDescriptor
from runtime.adapters.providers.base import ProviderRequest

from .base import HostCapabilities, HostCapabilityError, HostSession, HostTurnRequest, HostTurnResult


STANDALONE_CAPABILITIES = frozenset({"start", "resume", "fork", "turn", "cancel", "usage"})


class StandaloneHostAdapter:
    def __init__(self, *, provider, model: str) -> None:
        self.provider = provider
        self.model = model

    def describe(self) -> AdapterDescriptor:
        return AdapterDescriptor(AdapterCategory.HOST, "standalone", "runtime-v1", STANDALONE_CAPABILITIES)

    def capabilities(self) -> HostCapabilities:
        return HostCapabilities("standalone", "runtime-v1", STANDALONE_CAPABILITIES)

    def uses_native_context(self, model: str) -> bool:
        capabilities = self.provider.capabilities(model or self.model)
        return "conversation_state" in capabilities.capabilities

    def start(self, configuration: Mapping[str, Any]) -> HostSession:
        return HostSession("standalone", str(uuid.uuid4()), configuration.get("model", self.model),
                           self.provider.describe().name if hasattr(self.provider, "describe") else "provider",
                           configuration=dict(configuration))

    def resume(self, session: HostSession) -> HostSession:
        return session

    def fork(self, session: HostSession) -> HostSession:
        return replace(session, native_session_id=str(uuid.uuid4()),
                       parent_native_session_id=session.native_session_id)

    def fork_at(self, session: HostSession, *, through_sequence: int, total_turns: int) -> HostSession:
        if through_sequence != total_turns:
            raise HostCapabilityError("standalone provider cannot fork from an arbitrary historical turn")
        return self.fork(session)

    def turn(self, session: HostSession, request: HostTurnRequest) -> HostTurnResult:
        callback = request.metadata.get("_runtime_on_turn_started")
        if callable(callback):
            callback(session.native_session_id)
        result = self.provider.complete(ProviderRequest(
            model=session.model or self.model, input=({"role": "user", "text": request.text},),
            required_capabilities=frozenset(request.metadata.get("required_capabilities", ())),
            optional_capabilities=frozenset(request.metadata.get("optional_capabilities", ())),
            structured_output=request.structured_output,
            previous_response_id=session.native_response_id,
            conversation_id=session.native_session_id if session.native_response_id else None,
            metadata=request.metadata,
        ))
        updated = replace(session, native_session_id=result.conversation_id or session.native_session_id,
                          native_response_id=result.response_id)
        return HostTurnResult(updated, result.response_id or str(uuid.uuid4()), result.status, result.text,
                              result.usage.__dict__, tuple({"type": item.type, **dict(item.data)} for item in result.events),
                              len(request.text.encode("utf-8")))

    def steer(self, session: HostSession, native_turn_id: str, text: str) -> HostTurnResult:
        raise HostCapabilityError("host standalone does not support same-turn steer")

    def interrupt(self, session: HostSession, native_turn_id: str) -> None:
        raise HostCapabilityError("standalone interrupt requires an active provider cancellation token")

    cancel = interrupt
