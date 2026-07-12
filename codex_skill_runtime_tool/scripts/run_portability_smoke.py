#!/usr/bin/env python3
"""Verify the installed wheel's public API and state schema without host dependencies."""

from __future__ import annotations

import argparse
import json
import platform
import tempfile
from pathlib import Path

import runtime
from runtime import Approval, ApprovalConflict, ApprovalService, DynamicContextError
from runtime.state.database import StateDatabase


PUBLIC_API = ["Approval", "ApprovalConflict", "ApprovalService", "DynamicContextError"]


def inspect(state_root: Path):
    database = StateDatabase(state_root)
    database.initialize()
    exports = {
        "Approval": Approval,
        "ApprovalConflict": ApprovalConflict,
        "ApprovalService": ApprovalService,
        "DynamicContextError": DynamicContextError,
    }
    if any(getattr(runtime, name, None) is not value for name, value in exports.items()):
        raise RuntimeError("installed runtime public API does not match stable exports")
    return {
        "schema_version": database.schema_version(),
        "runtime_version": runtime.__version__,
        "public_api": PUBLIC_API,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.state_root:
        payload = inspect(args.state_root)
    else:
        with tempfile.TemporaryDirectory() as raw_tmp:
            payload = inspect(Path(raw_tmp))
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(args.output.suffix + ".tmp")
        temporary.write_text(rendered, encoding="utf-8")
        temporary.replace(args.output)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
