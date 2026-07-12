from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from runtime.mcp_oauth import (
    complete_oauth_authorization,
    start_oauth_authorization,
    stored_oauth_headers,
)
from runtime.secure_store import SecureTokenStore, TokenRecord, stable_server_key


class McpOAuthTests(unittest.TestCase):
    def test_missing_expired_refresh_and_rejected_authorization_are_explicit(self) -> None:
        responses = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8")
                responses.append(body)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "access_token": "fresh", "token_type": "Bearer", "expires_in": 3600,
                }).encode("utf-8"))

            def log_message(self, format, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as raw_tmp:
                root = Path(raw_tmp)
                state = root / "state"
                config = {
                    "type": "http", "url": "https://mcp.example.test",
                    "oauth": {
                        "authorizationUrl": "https://auth.example.test/authorize",
                        "tokenUrl": f"http://127.0.0.1:{server.server_port}/token",
                        "clientId": "client",
                    },
                }
                with patch.dict(os.environ, {"SKILL_RUNTIME_STATE_ROOT": str(state)}):
                    self.assertEqual({}, stored_oauth_headers(
                        project_root=root, server_name="fixture", config=config,
                    ))
                    key = stable_server_key("fixture", config)
                    SecureTokenStore(root).write(TokenRecord(
                        key, "expired", refresh_token="refresh", expires_at=time.time() - 10,
                    ))
                    refreshed = stored_oauth_headers(
                        project_root=root, server_name="fixture", config=config,
                    )
                    started = start_oauth_authorization(
                        project_root=root, server_name="new", config=config,
                    )
                    with self.assertRaisesRegex(RuntimeError, "state mismatch"):
                        complete_oauth_authorization(
                            project_root=root, server_name="new", config=config,
                            callback_url=started["redirect_uri"] + "?code=denied&state=wrong",
                        )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual("Bearer fresh", refreshed["Authorization"])
        self.assertIn("grant_type=refresh_token", responses[0])
        self.assertEqual("auth_url", started["status"])


if __name__ == "__main__":
    unittest.main()
