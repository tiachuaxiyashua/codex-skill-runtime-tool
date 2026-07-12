"""Canonical runtime identities for versioned vendor Hook events."""

from __future__ import annotations

import re


_EVENTS = {
    "pretooluse": "tool.pre",
    "beforetooluse": "tool.pre",
    "posttooluse": "tool.post",
    "aftertooluse": "tool.post",
    "posttoolusefailure": "tool.failure",
    "toolfailure": "tool.failure",
    "permissionrequest": "permission.request",
    "userpromptsubmit": "prompt.submit",
    "notification": "notification",
    "stop": "turn.stop",
    "subagentstart": "agent.start",
    "subagentstop": "agent.stop",
    "precompact": "context.compact.pre",
    "postcompact": "context.compact.post",
    "sessionstart": "session.start",
    "sessionend": "session.end",
    "setup": "session.setup",
    "configchange": "config.change",
    "worktreecreate": "workspace.create",
    "worktreeremove": "workspace.remove",
}


def canonical_hook_event(vendor: str, event: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "", str(event).lower())
    return _EVENTS.get(normalized, f"vendor.{vendor}.{normalized or 'unknown'}")
