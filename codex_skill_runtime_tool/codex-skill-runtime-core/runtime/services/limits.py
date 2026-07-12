from __future__ import annotations

import threading
from collections import deque


class QuotaExceeded(RuntimeError):
    pass


class BoundedEventQueue:
    def __init__(self, *, max_items: int) -> None:
        if max_items < 1:
            raise ValueError("max_items must be positive")
        self.max_items = max_items
        self._items = deque()
        self._lock = threading.RLock()

    def put(self, item) -> None:
        with self._lock:
            if len(self._items) >= self.max_items:
                raise QuotaExceeded("event queue is full; retry later")
            self._items.append(item)

    def get(self):
        with self._lock:
            if not self._items:
                raise IndexError("event queue is empty")
            return self._items.popleft()

    def items(self):
        with self._lock:
            return tuple(self._items)


class SessionQuota:
    KEYS = ("events", "artifact_bytes", "active_operations")

    def __init__(self, *, max_events: int, max_artifact_bytes: int, max_active_operations: int) -> None:
        self.limits = {"events": max_events, "artifact_bytes": max_artifact_bytes,
                       "active_operations": max_active_operations}
        if any(value < 0 for value in self.limits.values()):
            raise ValueError("quota limits cannot be negative")
        self._usage = {key: 0 for key in self.KEYS}
        self._lock = threading.RLock()

    def reserve(self, **values) -> None:
        unknown = set(values) - set(self.KEYS)
        if unknown or any(int(value) < 0 for value in values.values()):
            raise ValueError(f"invalid quota reservation: {sorted(unknown)}")
        with self._lock:
            proposed = {key: self._usage[key] + int(values.get(key, 0)) for key in self.KEYS}
            exceeded = [key for key in self.KEYS if proposed[key] > self.limits[key]]
            if exceeded:
                raise QuotaExceeded(f"session quota exceeded: {', '.join(exceeded)}")
            self._usage = proposed

    def release(self, **values) -> None:
        with self._lock:
            for key, value in values.items():
                if key not in self.KEYS or int(value) < 0:
                    raise ValueError(f"invalid quota release: {key}")
                self._usage[key] = max(0, self._usage[key] - int(value))

    def usage(self):
        with self._lock:
            return dict(self._usage)
