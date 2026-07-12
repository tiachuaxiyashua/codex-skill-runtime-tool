from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path


CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.hosts.claude_channel import ClaudeChannelBridge
from runtime.adapters.tools.mcp.session import McpSession
from runtime.orchestration.channels import ChannelService
from runtime.state.database import StateDatabase


class ClaudeChannelReferenceLiveTests(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("CLAUDE_FAKECHAT_PLUGIN") and os.environ.get("SKILL_RUNTIME_BUN"),
        "CLAUDE_FAKECHAT_PLUGIN and SKILL_RUNTIME_BUN are required for the live Channel gate",
    )
    def test_official_fakechat_pushes_into_runtime_and_accepts_reply(self) -> None:
        plugin = Path(os.environ["CLAUDE_FAKECHAT_PLUGIN"]).resolve()
        bun = Path(os.environ["SKILL_RUNTIME_BUN"]).resolve()
        self.assertTrue((plugin / "server.ts").is_file())
        self.assertTrue(bun.is_file())
        port = self._free_port()
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            environment = dict(os.environ)
            environment.update({"HOME": str(root / "home"), "FAKECHAT_PORT": str(port)})
            process_group = {}
            if os.name == "posix":
                process_group["start_new_session"] = True
            elif os.name == "nt":
                process_group["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            process = subprocess.Popen(
                [str(bun), "run", "--cwd", str(plugin), "--shell=bun", "--silent", "start"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1, env=environment, **process_group,
            )
            session = McpSession(
                process, protocol_versions=("2025-11-25", "2025-03-26", "2024-11-05"),
                timeout_seconds=60,
            )
            channels = ChannelService(StateDatabase(root / "state"))
            channel = channels.create(
                "fakechat", identity={"provider": "claude", "chat_id": "web"},
                pairing={"senders": ["web"]},
            )
            try:
                bridge = ClaudeChannelBridge(session, channels, channel.id)
                info = bridge.initialize()
                self._wait_http(port)
                self._upload(port, "live-message-1", "CHANNEL_REFERENCE_LIVE")
                events = bridge.wait_and_drain(timeout_seconds=10)
                reply = bridge.reply("CHANNEL_REFERENCE_REPLY", reply_to="live-message-1")
            finally:
                session.close()

            replay = channels.replay(channel.id)

        self.assertEqual("fakechat", info.server_info["name"])
        self.assertIn("claude/channel", info.capabilities["experimental"])
        self.assertEqual(1, len(events))
        self.assertEqual("CHANNEL_REFERENCE_LIVE", replay[0].payload["content"])
        self.assertEqual("live-message-1", replay[0].event_id)
        self.assertFalse(reply.get("isError", False), reply)
        self.assertIn("sent", reply["content"][0]["text"])

    @staticmethod
    def _free_port() -> int:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            return int(listener.getsockname()[1])

    @staticmethod
    def _wait_http(port: int) -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1) as response:
                    if response.status == 200:
                        return
            except Exception:
                time.sleep(0.05)
        raise TimeoutError("fakechat HTTP server did not become ready")

    @staticmethod
    def _upload(port: int, message_id: str, text: str) -> None:
        boundary = "runtime-channel-boundary"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"id\"\r\n\r\n"
            f"{message_id}\r\n--{boundary}\r\n"
            "Content-Disposition: form-data; name=\"text\"\r\n\r\n"
            f"{text}\r\n--{boundary}--\r\n"
        ).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/upload", data=body, method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            if response.status != 204:
                raise RuntimeError(f"fakechat upload returned {response.status}")


if __name__ == "__main__":
    unittest.main()
