from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock


CORE_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = CORE_ROOT.parent
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.providers.base import (
    ProviderEvent,
    ProviderResult,
    ProviderToolCall,
    ProviderUsage,
)


def load_runner():
    path = PROJECT_ROOT / "scripts" / "run_live_provider_qualification.py"
    spec = importlib.util.spec_from_file_location("run_live_provider_qualification", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LiveProviderQualificationTests(unittest.TestCase):
    def test_requests_force_tool_image_reasoning_and_provider_extensions(self) -> None:
        runner = load_runner()

        openai = runner.build_request("openai", "gpt-live")
        anthropic = runner.build_request("anthropic", "claude-live")

        for request in (openai, anthropic):
            self.assertEqual("runtime_probe", request.metadata["tool_choice"])
            self.assertEqual(("text", "image"), request.modalities)
            self.assertEqual("runtime_probe", request.tools[0]["name"])
            self.assertEqual(["text", "image"], [
                block["type"] for block in request.input[0]["content"]
            ])
        self.assertEqual({"effort": "low", "summary": "auto"}, openai.reasoning)
        self.assertEqual("low", anthropic.reasoning["effort"])
        self.assertGreaterEqual(anthropic.reasoning["budget_tokens"], 1024)
        self.assertEqual({"messages": True}, anthropic.cache)

    def test_qualification_requires_tool_token_usage_response_and_redaction(self) -> None:
        runner = load_runner()
        result = ProviderResult(
            provider="anthropic-messages",
            status="SUCCESS",
            tool_calls=(ProviderToolCall(
                "tool-1", "runtime_probe", {"token": runner.LIVE_TOKEN},
            ),),
            usage=ProviderUsage(11, 7, 3, 0, True),
            response_id="msg-live",
            events=(ProviderEvent("vendor_event", {"event": {
                "type": "thinking_delta", "redacted": True,
            }}),),
        )

        evidence = runner.validate_result("anthropic", "claude-live", result)

        self.assertEqual("SUCCESS", evidence["status"])
        self.assertEqual("runtime_probe", evidence["tool_calls"][0]["name"])
        self.assertNotIn("private", str(evidence).lower())
        for invalid in (
            ProviderResult("anthropic", "SUCCESS", usage=result.usage, response_id="msg"),
            ProviderResult("anthropic", "SUCCESS", tool_calls=result.tool_calls,
                           usage=ProviderUsage(), response_id="msg"),
            ProviderResult("anthropic", "SUCCESS", tool_calls=result.tool_calls, usage=result.usage),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(runner.QualificationError):
                runner.validate_result("anthropic", "claude-live", invalid)

    def test_main_fails_closed_before_network_when_required_configuration_is_missing(self) -> None:
        runner = load_runner()
        names = (
            "OPENAI_API_KEY", "OPENAI_LIVE_MODEL",
            "ANTHROPIC_API_KEY", "ANTHROPIC_LIVE_MODEL",
        )
        with mock.patch.dict(os.environ, {name: "" for name in names}, clear=False):
            self.assertEqual(2, runner.main(["--provider", "all"]))


if __name__ == "__main__":
    unittest.main()
