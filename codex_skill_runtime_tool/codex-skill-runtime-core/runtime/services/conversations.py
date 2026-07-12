from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

from runtime.adapters.hosts.base import HostSession, HostTurnRequest
from runtime.services.context_assembler import ContextAssembler, ContextItem
from runtime.state.database import StateDatabase


class ConversationConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class SessionSnapshot:
    host: str
    provider: str
    model: str
    component_hash: str
    tools: Tuple[str, ...]
    mode: str
    approval_policy: str
    extensions: Mapping[str, Any] = None

    def to_dict(self) -> Dict[str, Any]:
        value = asdict(self)
        value["tools"] = list(self.tools)
        value["extensions"] = dict(self.extensions or {})
        return value

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SessionSnapshot":
        return cls(str(value["host"]), str(value["provider"]), str(value["model"]),
                   str(value["component_hash"]), tuple(value.get("tools", ())), str(value["mode"]),
                   str(value["approval_policy"]), dict(value.get("extensions", {})))


@dataclass(frozen=True)
class Conversation:
    id: str
    snapshot: SessionSnapshot
    native_session_id: str
    native_response_id: Optional[str]
    status: str
    parent_id: Optional[str] = None
    inherited_through_sequence: Optional[int] = None
    active_turn_id: Optional[str] = None


@dataclass(frozen=True)
class ConversationTurn:
    id: str
    conversation_id: str
    sequence: int
    native_turn_id: str
    input_text: str
    output_text: str
    status: str
    usage: Mapping[str, Any]
    request_bytes: int
    events: Tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class ContinuityMetrics:
    turn_count: int
    incremental_input_bytes: int
    repeated_input_bytes: int
    full_history_baseline_bytes: int


class ConversationService:
    def __init__(self, database: StateDatabase, hosts: Mapping[str, Any]) -> None:
        self.database = database
        self.database.initialize()
        self.hosts = dict(hosts)

    def start(self, snapshot: SessionSnapshot) -> Conversation:
        host = self._host(snapshot.host)
        configuration = dict((snapshot.extensions or {}).get("host_configuration") or {})
        configuration.update({"approval_policy": snapshot.approval_policy, "mode": snapshot.mode})
        if snapshot.model:
            configuration["model"] = snapshot.model
        native = host.start(configuration)
        conversation = Conversation(str(uuid.uuid4()), snapshot, native.native_session_id,
                                    native.native_response_id, "RUNNING")
        self._write_binding(conversation)
        return conversation

    def get(self, conversation_id: str) -> Conversation:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM conversation_bindings WHERE id=?", (conversation_id,)).fetchone()
        if row is None:
            raise KeyError(conversation_id)
        return _conversation(row)

    def resume(self, conversation_id: str) -> Conversation:
        conversation = self.get(conversation_id)
        native = self._host(conversation.snapshot.host).resume(_host_session(conversation))
        updated = replace(conversation, native_session_id=native.native_session_id,
                          native_response_id=native.native_response_id or conversation.native_response_id)
        self._write_binding(updated)
        return updated

    def switch_mode(self, conversation_id: str, mode: str, *, allow_degraded: bool = False) -> Conversation:
        normalized = str(mode).strip().lower()
        if normalized not in {"plan", "review", "execute"}:
            raise ConversationConflict(f"unsupported conversation mode: {mode}")
        conversation = self.get(conversation_id)
        if conversation.status != "RUNNING":
            raise ConversationConflict(f"conversation is terminal: {conversation.status}")
        host = self._host(conversation.snapshot.host)
        capabilities = host.capabilities().capabilities
        required = "turn" if normalized == "execute" else normalized
        extensions = dict(conversation.snapshot.extensions or {})
        if required not in capabilities:
            if not allow_degraded:
                raise ConversationConflict(
                    f"host {conversation.snapshot.host} does not support mode {normalized}"
                )
            extensions.update({
                "degraded_mode": normalized,
                "degraded_reason": f"host lacks {required} capability",
            })
            updated = replace(
                conversation,
                snapshot=replace(conversation.snapshot, extensions=extensions),
            )
            self._write_binding(updated)
            return updated
        extensions.pop("degraded_mode", None)
        extensions.pop("degraded_reason", None)
        updated = replace(
            conversation,
            snapshot=replace(conversation.snapshot, mode=normalized, extensions=extensions),
        )
        self._write_binding(updated)
        native = host.resume(_host_session(updated))
        updated = replace(
            updated,
            native_session_id=native.native_session_id,
            native_response_id=native.native_response_id or updated.native_response_id,
        )
        self._write_binding(updated)
        return updated

    def turn(self, conversation_id: str, text: str, *, structured_output: Mapping[str, Any] = None,
             metadata: Mapping[str, Any] = None) -> ConversationTurn:
        conversation = self.get(conversation_id)
        if conversation.status in {"CANCELLED", "FAILED", "COMPLETED"}:
            raise ConversationConflict(f"conversation is terminal: {conversation.status}")
        host = self._host(conversation.snapshot.host)
        request = self._turn_request(conversation, host, text, structured_output=structured_output,
                                     metadata=metadata)
        result = host.turn(_host_session(conversation), request)
        with self.database.transaction(write=True) as connection:
            sequence = int(connection.execute(
                "SELECT COALESCE(MAX(sequence),0)+1 FROM conversation_turns WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()[0])
            turn_id = str(uuid.uuid4())
            usage = dict(result.usage)
            request_bytes = int(result.request_bytes or len(text.encode("utf-8")))
            connection.execute(
                """INSERT INTO conversation_turns(id,conversation_id,sequence,native_turn_id,input_text,
                   output_text,status,usage_json,request_bytes,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (turn_id, conversation_id, sequence, result.native_turn_id, text, result.text, result.status,
                 _json(usage), request_bytes, _now()),
            )
            connection.execute(
                """UPDATE conversation_bindings SET native_session_id=?,native_response_id=?,
                   active_turn_id=NULL,updated_at=? WHERE id=?""",
                (result.session.native_session_id, result.session.native_response_id, _now(), conversation_id),
            )
        return ConversationTurn(turn_id, conversation_id, sequence, result.native_turn_id, text, result.text,
                                result.status, usage, request_bytes, tuple(result.events))

    def _turn_request(self, conversation: Conversation, host: Any, text: str, *,
                      structured_output: Mapping[str, Any] = None,
                      metadata: Mapping[str, Any] = None) -> HostTurnRequest:
        request_metadata = dict(metadata or {})
        if _uses_native_context(host, conversation.snapshot.model):
            request_metadata["runtime_context_mode"] = "native"
            return HostTurnRequest(text, structured_output=structured_output, metadata=request_metadata)
        extensions = dict(conversation.snapshot.extensions or {})
        context_window = int(extensions.get("context_window") or 0)
        if context_window <= 0:
            raise ConversationConflict(
                f"context window is unknown for stateless model {conversation.snapshot.model!r}"
            )
        reserved_output = int(extensions.get("reserved_output") or min(4096, context_window // 4))
        assembler = ContextAssembler(
            context_window=context_window,
            reserved_output=reserved_output,
            system_budget=int(extensions.get("system_budget") or 0),
            tool_budget=int(extensions.get("tool_budget") or 0),
        )
        items = []
        for turn in self.list_turns(conversation.id):
            items.append(ContextItem(
                f"turn-{turn.sequence}", "conversation",
                f"User: {turn.input_text}\nAssistant: {turn.output_text}", turn.sequence,
            ))
        assembled = assembler.assemble(
            system=str(extensions.get("system_context") or ""),
            tools=str(extensions.get("tool_context") or ""),
            items=items,
            summary=str(extensions.get("summary") or ""),
            new_turn=text,
        )
        request_metadata.update({
            "runtime_context_mode": "assembled",
            "runtime_estimated_tokens": assembled.estimated_tokens,
            "runtime_included_context_ids": assembled.included_ids,
            "runtime_omitted_context_ids": assembled.omitted_ids,
        })
        return HostTurnRequest(assembled.text, structured_output=structured_output, metadata=request_metadata)

    def fork(self, conversation_id: str, *, through_sequence: int) -> Conversation:
        parent = self.get(conversation_id)
        visible = self.list_turns(conversation_id)
        if through_sequence < 0 or through_sequence > len(visible):
            raise ConversationConflict("fork sequence is outside visible history")
        host = self._host(parent.snapshot.host)
        if not hasattr(host, "fork_at"):
            raise ConversationConflict(f"host {parent.snapshot.host} cannot fork from a selected turn")
        native = host.fork_at(_host_session(parent), through_sequence=through_sequence,
                              total_turns=len(visible))
        child = Conversation(str(uuid.uuid4()), parent.snapshot, native.native_session_id,
                             native.native_response_id, "RUNNING", parent.id, through_sequence)
        self._write_binding(child)
        return child

    def list_turns(self, conversation_id: str) -> Tuple[ConversationTurn, ...]:
        conversation = self.get(conversation_id)
        inherited = ()
        if conversation.parent_id and conversation.inherited_through_sequence:
            inherited = self.list_turns(conversation.parent_id)[:conversation.inherited_through_sequence]
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM conversation_turns WHERE conversation_id=? ORDER BY sequence", (conversation_id,)
            ).fetchall()
        own = tuple(_turn(row) for row in rows)
        return tuple(inherited) + own

    def set_active_turn(self, conversation_id: str, native_turn_id: str) -> None:
        with self.database.transaction(write=True) as connection:
            changed = connection.execute(
                "UPDATE conversation_bindings SET active_turn_id=?,updated_at=? WHERE id=? AND status='RUNNING'",
                (native_turn_id, _now(), conversation_id),
            ).rowcount
        if changed != 1:
            raise ConversationConflict("cannot set active turn on terminal or missing conversation")

    def steer(self, conversation_id: str, expected_turn_id: str, text: str):
        conversation = self.get(conversation_id)
        if conversation.active_turn_id != expected_turn_id:
            raise ConversationConflict("stale active turn precondition")
        return self._host(conversation.snapshot.host).steer(
            _host_session(conversation), expected_turn_id, text,
        )

    def cancel(self, conversation_id: str, native_turn_id: str) -> bool:
        conversation = self.get(conversation_id)
        with self.database.transaction(write=True) as connection:
            changed = connection.execute(
                """UPDATE conversation_bindings SET status='CANCELLED',active_turn_id=NULL,updated_at=?
                   WHERE id=? AND status NOT IN ('CANCELLED','FAILED','COMPLETED')""",
                (_now(), conversation_id),
            ).rowcount
        if changed:
            self._host(conversation.snapshot.host).interrupt(_host_session(conversation), native_turn_id)
        return bool(changed)

    def metrics(self, conversation_id: str) -> ContinuityMetrics:
        turns = self.list_turns(conversation_id)
        sizes = [len(item.input_text.encode("utf-8")) for item in turns]
        incremental = sum(item.request_bytes for item in turns)
        baseline = sum(sum(sizes[:index + 1]) for index in range(len(sizes)))
        repeated = max(0, incremental - sum(sizes))
        return ContinuityMetrics(len(turns), incremental, repeated, baseline)

    def _write_binding(self, value: Conversation) -> None:
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                """INSERT INTO conversation_bindings(id,host,provider,model,native_session_id,
                   native_response_id,parent_id,inherited_through_sequence,snapshot_json,status,active_turn_id,
                   created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET native_session_id=excluded.native_session_id,
                   native_response_id=excluded.native_response_id,snapshot_json=excluded.snapshot_json,
                   status=excluded.status,active_turn_id=excluded.active_turn_id,updated_at=excluded.updated_at""",
                (value.id, value.snapshot.host, value.snapshot.provider, value.snapshot.model,
                 value.native_session_id, value.native_response_id, value.parent_id,
                 value.inherited_through_sequence, _json(value.snapshot.to_dict()), value.status,
                 value.active_turn_id, now, now),
            )

    def _host(self, name: str):
        try:
            return self.hosts[name]
        except KeyError as exc:
            raise ConversationConflict(f"host is unavailable: {name}") from exc


def _conversation(row) -> Conversation:
    return Conversation(str(row["id"]), SessionSnapshot.from_dict(json.loads(row["snapshot_json"])),
                        str(row["native_session_id"]), row["native_response_id"], str(row["status"]),
                        row["parent_id"], row["inherited_through_sequence"], row["active_turn_id"])


def _turn(row) -> ConversationTurn:
    return ConversationTurn(str(row["id"]), str(row["conversation_id"]), int(row["sequence"]),
                            str(row["native_turn_id"]), str(row["input_text"]), str(row["output_text"]),
                            str(row["status"]), json.loads(row["usage_json"]), int(row["request_bytes"]))


def _host_session(value: Conversation) -> HostSession:
    return HostSession(value.snapshot.host, value.native_session_id, value.snapshot.model,
                       value.snapshot.provider, value.native_response_id,
                       configuration={"model": value.snapshot.model,
                                      "approval_policy": value.snapshot.approval_policy,
                                      "mode": value.snapshot.mode})


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _uses_native_context(host: Any, model: str) -> bool:
    explicit = getattr(host, "uses_native_context", None)
    if callable(explicit):
        return bool(explicit(model))
    capabilities = getattr(host, "capabilities", None)
    if not callable(capabilities):
        return True
    return "resume" in capabilities().capabilities
