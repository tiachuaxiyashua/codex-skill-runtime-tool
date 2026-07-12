from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from .base import CancellationToken, ProviderError, classify_provider_error


@dataclass(frozen=True)
class TransportRequest:
    method: str
    url: str
    headers: Mapping[str, str]
    json: Mapping[str, Any]
    timeout_seconds: float = 120.0
    idempotency_key: Optional[str] = None
    cancellation: Optional[CancellationToken] = None


class UrllibSseTransport:
    def stream(self, request: TransportRequest):
        if request.cancellation:
            request.cancellation.raise_if_cancelled()
        headers = dict(request.headers)
        headers.setdefault("accept", "text/event-stream")
        if request.idempotency_key:
            headers.setdefault("idempotency-key", request.idempotency_key)
        data = json.dumps(request.json, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        http_request = urllib.request.Request(request.url, data=data, headers=headers, method=request.method)
        try:
            with urllib.request.urlopen(http_request, timeout=request.timeout_seconds) as response:
                for raw_line in response:
                    if request.cancellation:
                        request.cancellation.raise_if_cancelled()
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    yield json.loads(payload)
        except urllib.error.HTTPError as exc:
            message = exc.read().decode("utf-8", errors="replace") or str(exc)
            raise classify_provider_error(status=exc.code, message=message, headers=dict(exc.headers)) from exc
        except ProviderError:
            raise
        except Exception as exc:
            raise classify_provider_error(status=None, message=str(exc), headers={}) from exc


class RetryingTransport:
    def __init__(self, transport, *, max_attempts: int = 3, sleep=time.sleep) -> None:
        self.transport = transport
        self.max_attempts = max(1, max_attempts)
        self.sleep = sleep

    def stream(self, request: TransportRequest):
        for attempt in range(1, self.max_attempts + 1):
            emitted = False
            try:
                if request.cancellation:
                    request.cancellation.raise_if_cancelled()
                for event in self.transport.stream(request):
                    emitted = True
                    yield event
                return
            except ProviderError as exc:
                replayable = request.method.upper() in {"GET", "HEAD", "OPTIONS"} or bool(request.idempotency_key)
                if emitted or not replayable or attempt >= self.max_attempts or not exc.retryable:
                    raise
                if request.cancellation:
                    request.cancellation.raise_if_cancelled()
                self.sleep(exc.retry_after_seconds or 0.0)
                if request.cancellation:
                    request.cancellation.raise_if_cancelled()
