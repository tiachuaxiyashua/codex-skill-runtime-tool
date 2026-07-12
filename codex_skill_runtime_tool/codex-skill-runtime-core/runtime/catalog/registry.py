"""Category-aware adapter registry."""

from __future__ import annotations

from typing import Dict, Optional, Tuple

from runtime.adapters.ports import AdapterCategory, AdapterDescriptor, PROTOCOL_BY_CATEGORY


class AdapterRegistrationError(ValueError):
    pass


class AdapterRegistry:
    def __init__(self) -> None:
        self._adapters: Dict[AdapterCategory, Dict[str, object]] = {category: {} for category in AdapterCategory}

    def register(self, adapter: object, *, category: Optional[AdapterCategory] = None) -> None:
        describe = getattr(adapter, "describe", None)
        if not callable(describe):
            raise AdapterRegistrationError("adapter does not provide describe()")
        descriptor = describe()
        if not isinstance(descriptor, AdapterDescriptor):
            raise AdapterRegistrationError("adapter describe() did not return AdapterDescriptor")
        selected = category or descriptor.category
        protocol = PROTOCOL_BY_CATEGORY[selected]
        if descriptor.category != selected or not isinstance(adapter, protocol):
            raise AdapterRegistrationError(f"adapter {descriptor.name!r} does not satisfy {selected.value} port")
        if not descriptor.name or descriptor.name != descriptor.name.strip():
            raise AdapterRegistrationError("adapter name must be a non-empty trimmed string")
        if descriptor.name in self._adapters[selected]:
            raise AdapterRegistrationError(f"duplicate {selected.value} adapter {descriptor.name!r}")
        self._adapters[selected][descriptor.name] = adapter

    def get(self, category: AdapterCategory, name: str) -> object:
        try:
            return self._adapters[category][name]
        except KeyError as exc:
            raise KeyError(f"unknown {category.value} adapter {name!r}") from exc

    def descriptor(self, category: AdapterCategory, name: str) -> AdapterDescriptor:
        return self.get(category, name).describe()

    def names(self, category: AdapterCategory) -> Tuple[str, ...]:
        return tuple(sorted(self._adapters[category]))

    def descriptors(self) -> Tuple[AdapterDescriptor, ...]:
        return tuple(
            self._adapters[category][name].describe()
            for category in AdapterCategory
            for name in sorted(self._adapters[category])
        )
