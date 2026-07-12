from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Tuple


@dataclass(frozen=True)
class ContextItem:
    id: str
    kind: str
    text: str
    priority: int = 0


@dataclass(frozen=True)
class AssembledContext:
    text: str
    included_ids: Tuple[str, ...]
    omitted_ids: Tuple[str, ...]
    estimated_tokens: int


@dataclass(frozen=True)
class IncrementalMetric:
    full_history_bytes: int
    incremental_bytes: int
    reduction_ratio: float


class ContextAssembler:
    def __init__(self, *, context_window: int, reserved_output: int,
                 system_budget: int = 0, tool_budget: int = 0, bytes_per_token: int = 4) -> None:
        if context_window < 1 or reserved_output < 0 or reserved_output >= context_window:
            raise ValueError("invalid context window or output reserve")
        if bytes_per_token < 1:
            raise ValueError("bytes_per_token must be positive")
        self.context_window = context_window
        self.reserved_output = reserved_output
        self.system_budget = system_budget
        self.tool_budget = tool_budget
        self.bytes_per_token = bytes_per_token

    def assemble(self, *, system: str, tools: str, items: Iterable[ContextItem], summary: str,
                 new_turn: str) -> AssembledContext:
        items = tuple(items)
        input_budget = self.context_window - self.reserved_output
        system = self._truncate(system, self.system_budget or input_budget)
        tools = self._truncate(tools, self.tool_budget or input_budget)
        required = (("system", system), ("tools", tools), ("summary", summary), ("new_turn", new_turn))
        parts = []
        for label, value in required:
            if value:
                parts.append(f"[{label}]\n{value}")
        required_tokens = self._tokens("\n\n".join(parts))
        if required_tokens > input_budget:
            remaining = max(0, input_budget - self._tokens("\n\n".join(parts[:-1])))
            parts[-1] = f"[new_turn]\n{self._truncate(new_turn, remaining)}"

        selected = []
        current_tokens = self._tokens("\n\n".join(parts))
        ordered = sorted(items, key=lambda item: (item.priority, item.id), reverse=True)
        for item in ordered:
            block = f"[{item.kind}:{item.id}]\n{item.text}"
            cost = self._tokens("\n\n" + block)
            if current_tokens + cost <= input_budget:
                selected.append((item, block))
                current_tokens += cost
        selected_ids = {item.id for item, _ in selected}
        history = [block for _, block in reversed(selected)]
        text = "\n\n".join(parts[:-1] + history + parts[-1:])
        if self._tokens(text) > input_budget:
            raise ValueError("required context exceeds input budget")
        return AssembledContext(text, tuple(item.id for item, _ in reversed(selected)),
                                tuple(item.id for item in items if item.id not in selected_ids),
                                self._tokens(text) + self.reserved_output)

    def benchmark_incremental(self, prompts: Iterable[str], *, native_conversation_id: str) -> IncrementalMetric:
        prompts = tuple(prompts)
        full = sum(len("\n".join(prompts[:index + 1]).encode("utf-8")) for index in range(len(prompts)))
        incremental = sum(len(prompt.encode("utf-8")) for prompt in prompts)
        reduction = 1.0 - (incremental / full) if full else 0.0
        return IncrementalMetric(full, incremental, reduction)

    def _tokens(self, value: str) -> int:
        size = len(value.encode("utf-8"))
        return (size + self.bytes_per_token - 1) // self.bytes_per_token

    def _truncate(self, value: str, max_tokens: int) -> str:
        data = value.encode("utf-8")
        limit = max(0, max_tokens * self.bytes_per_token)
        if len(data) <= limit:
            return value
        return data[:limit].decode("utf-8", errors="ignore")
