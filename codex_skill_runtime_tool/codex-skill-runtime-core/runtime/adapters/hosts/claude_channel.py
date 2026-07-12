from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Mapping

from runtime.orchestration.channels import ChannelAttachment


CHANNEL_CAPABILITY = "claude/channel"
CHANNEL_NOTIFICATION = "notifications/claude/channel"


class ClaudeChannelUnavailable(RuntimeError):
    pass


class ClaudeChannelBridge:
    """Bridge Claude's MCP Channel extension into the durable Runtime channel ledger."""

    def __init__(self, session, channels, channel_id: str) -> None:
        self.session = session
        self.channels = channels
        self.channel_id = channel_id
        self.info = None

    def initialize(self):
        info = self.session.initialize()
        experimental = info.capabilities.get("experimental", {})
        if not isinstance(experimental, Mapping) or CHANNEL_CAPABILITY not in experimental:
            raise ClaudeChannelUnavailable(
                f"MCP server {info.server_info.get('name', '<unknown>')} does not declare {CHANNEL_CAPABILITY}",
            )
        self.info = info
        return info

    def wait_and_drain(self, *, timeout_seconds: float):
        if self.info is None:
            self.initialize()
        first = self.session.wait_for_notification(
            CHANNEL_NOTIFICATION, timeout_seconds=timeout_seconds,
        )
        if first is None:
            return ()
        notifications = (first,) + self.session.pop_notifications(CHANNEL_NOTIFICATION)
        return tuple(self.ingest_notification(item) for item in notifications)

    def ingest_notification(self, notification: Mapping):
        if notification.get("method") != CHANNEL_NOTIFICATION:
            raise ValueError(f"unexpected Channel notification: {notification.get('method')}")
        params = notification.get("params", {})
        if not isinstance(params, Mapping):
            raise ValueError("Channel notification params and meta must be objects")
        meta = params.get("meta", {})
        if not isinstance(meta, Mapping):
            raise ValueError("Channel notification params and meta must be objects")
        event_id = str(meta.get("message_id") or "")
        sender = str(meta.get("user") or meta.get("chat_id") or "")
        if not event_id or not sender:
            raise ValueError("Channel notification requires message_id and user/chat_id")
        attachments = ()
        file_path = meta.get("file_path")
        if file_path:
            path = Path(str(file_path))
            content = path.read_bytes()
            attachments = (ChannelAttachment(
                path.name, mimetypes.guess_type(path.name)[0] or "application/octet-stream", content,
            ),)
        return self.channels.ingest(
            self.channel_id,
            event_id=event_id,
            sender=sender,
            payload={"content": str(params.get("content") or ""), "meta": dict(meta)},
            attachments=attachments,
        )

    def reply(self, text: str, *, reply_to: str = "", files=()):
        if self.info is None:
            self.initialize()
        arguments = {"text": text}
        if reply_to:
            arguments["reply_to"] = reply_to
        if files:
            arguments["files"] = [str(path) for path in files]
        result = self.session.call_tool("reply", arguments)
        if result.get("isError"):
            raise RuntimeError(f"Channel reply failed: {result}")
        return result
