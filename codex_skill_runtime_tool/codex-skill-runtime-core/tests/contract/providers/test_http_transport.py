from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.providers.base import (
    CancellationToken, ProviderError, ProviderErrorCategory,
)
from runtime.adapters.providers.transport import RetryingTransport, TransportRequest, UrllibSseTransport


class Handler(BaseHTTPRequestHandler):
    attempts = 0
    bodies = []

    def do_POST(self):
        type(self).attempts += 1
        length = int(self.headers.get("Content-Length", "0"))
        type(self).bodies.append(json.loads(self.rfile.read(length)))
        if self.path == "/retry" and type(self).attempts == 1:
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.end_headers()
            self.wfile.write(b"rate limited")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b'data: {"type":"one"}\n\n')
        self.wfile.write(b'data: {"type":"two"}\n\n')
        self.wfile.write(b'data: [DONE]\n\n')

    def log_message(self, format, *args):
        pass


class HttpTransportTests(unittest.TestCase):
    def setUp(self):
        Handler.attempts = 0
        Handler.bodies = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_sse_transport_parses_events_and_sends_idempotency(self) -> None:
        request = TransportRequest("POST", self.url("/ok"), {"content-type": "application/json"},
                                   {"hello": "world"}, idempotency_key="stable")
        events = tuple(UrllibSseTransport().stream(request))
        self.assertEqual(("one", "two"), tuple(item["type"] for item in events))
        self.assertEqual([{"hello": "world"}], Handler.bodies)

    def test_retrying_transport_retries_rate_limit_with_same_body(self) -> None:
        request = TransportRequest("POST", self.url("/retry"), {}, {"value": 1}, idempotency_key="stable")
        events = tuple(RetryingTransport(UrllibSseTransport(), max_attempts=2, sleep=lambda _: None).stream(request))
        self.assertEqual(2, Handler.attempts)
        self.assertEqual([{"value": 1}, {"value": 1}], Handler.bodies)
        self.assertEqual("two", events[-1]["type"])

    def test_cancelled_request_does_not_open_connection(self) -> None:
        token = CancellationToken()
        token.cancel("user")
        request = TransportRequest("POST", self.url("/ok"), {}, {}, cancellation=token)
        with self.assertRaises(Exception) as raised:
            tuple(UrllibSseTransport().stream(request))
        self.assertEqual(ProviderErrorCategory.CANCELLED, raised.exception.category)
        self.assertEqual(0, Handler.attempts)

    def test_partial_stream_is_never_retried_or_duplicated(self) -> None:
        class PartialThenFail:
            attempts = 0

            def stream(self, request):
                self.attempts += 1
                yield {"type": "text_delta", "text": "partial"}
                raise ProviderError(ProviderErrorCategory.TIMEOUT, "interrupted", retryable=True)

        transport = PartialThenFail()
        request = TransportRequest("POST", self.url("/ok"), {}, {}, idempotency_key="stable")
        stream = RetryingTransport(transport, max_attempts=3, sleep=lambda _: None).stream(request)

        self.assertEqual("partial", next(stream)["text"])
        with self.assertRaises(ProviderError):
            next(stream)
        self.assertEqual(1, transport.attempts)

    def test_non_idempotent_request_is_not_retried(self) -> None:
        class AlwaysRateLimited:
            attempts = 0

            def stream(self, request):
                self.attempts += 1
                raise ProviderError(ProviderErrorCategory.RATE_LIMIT, "retry", retryable=True)
                yield

        transport = AlwaysRateLimited()
        request = TransportRequest("POST", self.url("/ok"), {}, {})

        with self.assertRaises(ProviderError):
            tuple(RetryingTransport(transport, max_attempts=3, sleep=lambda _: None).stream(request))
        self.assertEqual(1, transport.attempts)

    def test_cancellation_during_backoff_prevents_retry(self) -> None:
        token = CancellationToken()

        class AlwaysRateLimited:
            attempts = 0

            def stream(self, request):
                self.attempts += 1
                raise ProviderError(ProviderErrorCategory.RATE_LIMIT, "retry", retryable=True)
                yield

        transport = AlwaysRateLimited()
        request = TransportRequest(
            "POST", self.url("/ok"), {}, {}, idempotency_key="stable", cancellation=token,
        )

        with self.assertRaises(ProviderError) as raised:
            tuple(RetryingTransport(
                transport, max_attempts=3, sleep=lambda _: token.cancel("user"),
            ).stream(request))
        self.assertEqual(ProviderErrorCategory.CANCELLED, raised.exception.category)
        self.assertEqual(1, transport.attempts)

    def url(self, path):
        return f"http://127.0.0.1:{self.server.server_port}{path}"


if __name__ == "__main__":
    unittest.main()
