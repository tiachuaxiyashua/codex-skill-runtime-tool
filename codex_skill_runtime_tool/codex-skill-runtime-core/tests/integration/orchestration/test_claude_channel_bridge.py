from __future__ import annotations

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.hosts.claude_channel import ClaudeChannelBridge, ClaudeChannelUnavailable
from runtime.adapters.tools.mcp.session import McpSession
from runtime.composition import build_runtime_composition
from runtime.orchestration.channels import ChannelService
from runtime.state.database import StateDatabase


CHANNEL_SERVER = r'''
import json, sys
def send(value): print(json.dumps(value), flush=True)
for line in sys.stdin:
 msg=json.loads(line); method=msg.get('method')
 if method=='initialize':
  send({'jsonrpc':'2.0','id':msg['id'],'result':{
   'protocolVersion':'2025-11-25','serverInfo':{'name':'fakechat','version':'0.1'},
   'capabilities':{'tools':{},'experimental':{'claude/channel':{}}}}})
 elif method=='notifications/initialized':
  send({'jsonrpc':'2.0','method':'notifications/claude/channel','params':{
   'content':'run qualification','meta':{
    'chat_id':'web','message_id':'message-1','user':'web','ts':'2026-07-12T00:00:00Z'}}})
  send({'jsonrpc':'2.0','method':'notifications/claude/channel','params':{
   'content':'second message','meta':{
    'chat_id':'web','message_id':'message-2','user':'web','ts':'2026-07-12T00:00:01Z'}}})
 elif method=='tools/call':
  send({'jsonrpc':'2.0','id':msg['id'],'result':{'content':[{'type':'text','text':
   'sent:'+msg['params']['arguments']['text']+':'+msg['params']['arguments']['reply_to']}],
   'isError':False}})
'''


class ClaudeChannelBridgeTests(unittest.TestCase):
    def test_production_composition_exposes_channel_bridge_factory(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            composition = build_runtime_composition(
                workspace=root, state_root=root / "state", host_name="standalone-openai",
                model="fixture", codex_env={"OPENAI_API_KEY": "fixture"},
            )
            try:
                channel = composition.channels.create("fakechat", identity={}, pairing={})
                bridge = composition.channel_bridge(object(), channel.id)
            finally:
                composition.close()

        self.assertIsInstance(bridge, ClaudeChannelBridge)

    def test_channel_capability_notification_enters_durable_channel_service_once(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            database = StateDatabase(Path(raw_tmp))
            channels = ChannelService(database)
            channel = channels.create(
                "fakechat", identity={"provider": "claude", "chat_id": "web"},
                pairing={"senders": ["web"]},
            )
            session = McpSession.stdio(
                [sys.executable, "-c", textwrap.dedent(CHANNEL_SERVER)],
                protocol_versions=("2025-11-25",), timeout_seconds=2,
            )
            try:
                bridge = ClaudeChannelBridge(session, channels, channel.id)
                info = bridge.initialize()
                events = bridge.wait_and_drain(timeout_seconds=2)
                reply = bridge.reply("CHANNEL_REPLY_OK", reply_to="message-1")
                duplicate = bridge.ingest_notification({
                    "method": "notifications/claude/channel",
                    "params": {"content": "run qualification", "meta": {
                        "chat_id": "web", "message_id": "message-1", "user": "web",
                    }},
                })
                with self.assertRaisesRegex(ValueError, "params and meta"):
                    bridge.ingest_notification({
                        "method": "notifications/claude/channel", "params": [],
                    })
            finally:
                session.close()

            replay = channels.replay(channel.id)

        self.assertEqual("fakechat", info.server_info["name"])
        self.assertEqual(2, len(events))
        self.assertEqual(events[0].id, duplicate.id)
        self.assertEqual(2, len(replay))
        self.assertEqual("run qualification", replay[0].payload["content"])
        self.assertEqual("second message", replay[1].payload["content"])
        self.assertEqual((1, 2), tuple(event.offset for event in replay))
        self.assertEqual("web", replay[0].sender)
        self.assertEqual("message-1", replay[0].event_id)
        self.assertEqual("sent:CHANNEL_REPLY_OK:message-1", reply["content"][0]["text"])

    def test_server_without_claude_channel_capability_fails_before_ingest(self) -> None:
        server = CHANNEL_SERVER.replace("'experimental':{'claude/channel':{}}", "'experimental':{}")
        with tempfile.TemporaryDirectory() as raw_tmp:
            channels = ChannelService(StateDatabase(Path(raw_tmp)))
            channel = channels.create("plain", identity={}, pairing={})
            session = McpSession.stdio(
                [sys.executable, "-c", textwrap.dedent(server)],
                protocol_versions=("2025-11-25",), timeout_seconds=2,
            )
            try:
                with self.assertRaises(ClaudeChannelUnavailable):
                    ClaudeChannelBridge(session, channels, channel.id).initialize()
            finally:
                session.close()


if __name__ == "__main__":
    unittest.main()
