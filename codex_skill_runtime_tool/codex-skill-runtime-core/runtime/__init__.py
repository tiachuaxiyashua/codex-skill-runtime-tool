"""Lightweight runtime for Claude Code skill workflows on Codex CLI."""

from .prompts import DynamicContextError
from .services.approvals import Approval, ApprovalConflict, ApprovalService


__all__ = [
    "Approval",
    "ApprovalConflict",
    "ApprovalService",
    "DynamicContextError",
    "__version__",
]

__version__ = "1.0.0"
