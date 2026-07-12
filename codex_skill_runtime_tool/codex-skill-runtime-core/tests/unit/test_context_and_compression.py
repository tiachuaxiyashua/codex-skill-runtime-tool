from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.services.context_assembler import ContextAssembler, ContextItem
from runtime.services.limits import BoundedEventQueue, QuotaExceeded, SessionQuota
from runtime.services.result_compression import ResultCompressor
from runtime.services.context_catalog import ContextCatalog, ContextSelectionError


class ContextAndCompressionTests(unittest.TestCase):
    def test_context_is_bounded_before_transport_and_preserves_authoritative_summary(self) -> None:
        assembler = ContextAssembler(context_window=100, reserved_output=20, system_budget=20, tool_budget=10)
        items = tuple(ContextItem(f"turn-{index}", "history", "x" * 80, priority=index) for index in range(5))
        assembled = assembler.assemble(
            system="system" * 10, tools="tools" * 10, items=items,
            summary="goal=ship; decision=stable; artifact=report.txt", new_turn="latest request",
        )
        self.assertLessEqual(assembled.estimated_tokens, 100)
        self.assertIn("goal=ship", assembled.text)
        self.assertIn("latest request", assembled.text)
        self.assertNotIn("turn-0", assembled.text)

    def test_incremental_context_reduces_ten_turn_repeated_bytes_by_half(self) -> None:
        assembler = ContextAssembler(context_window=10000, reserved_output=500)
        prompts = [f"turn-{index}:" + "x" * 200 for index in range(10)]
        metric = assembler.benchmark_incremental(prompts, native_conversation_id="native-1")
        self.assertGreaterEqual(metric.reduction_ratio, 0.5)
        self.assertEqual(sum(len(item.encode()) for item in prompts), metric.incremental_bytes)

    def test_context_generator_reports_omitted_items(self) -> None:
        assembler = ContextAssembler(context_window=40, reserved_output=10)
        items = (ContextItem(f"item-{index}", "history", "x" * 100, priority=index)
                 for index in range(3))
        assembled = assembler.assemble(system="", tools="", items=items, summary="summary", new_turn="new")
        self.assertEqual(3, len(assembled.included_ids) + len(assembled.omitted_ids))

    def test_structural_compression_preserves_semantics_and_falls_back_on_failure(self) -> None:
        payload = {
            "status": "ERROR", "error": "build failed", "path": "dist/report.json",
            "url": "https://example.test/result", "count": 120,
            "rows": [{"id": index, "value": "x" * 80} for index in range(120)],
        }
        compressor = ResultCompressor(min_bytes=100, target_bytes=900)
        compressed = compressor.compress(payload)
        self.assertTrue(compressed.compressed)
        self.assertEqual("ERROR", compressed.value["status"])
        self.assertEqual("build failed", compressed.value["error"])
        self.assertEqual("dist/report.json", compressed.value["path"])
        self.assertGreaterEqual(compressed.savings_ratio, 0.3)

        failing = ResultCompressor(min_bytes=1, strategy=lambda value, target: (_ for _ in ()).throw(RuntimeError("bad")))
        fallback = failing.compress(payload)
        self.assertFalse(fallback.compressed)
        self.assertEqual(payload, fallback.value)
        self.assertIn("bad", fallback.error)

    def test_queue_and_session_quota_reject_before_mutation(self) -> None:
        queue = BoundedEventQueue(max_items=2)
        queue.put({"id": 1})
        queue.put({"id": 2})
        with self.assertRaises(QuotaExceeded):
            queue.put({"id": 3})
        self.assertEqual(({"id": 1}, {"id": 2}), queue.items())

        quota = SessionQuota(max_events=2, max_artifact_bytes=10, max_active_operations=1)
        quota.reserve(events=2, artifact_bytes=10, active_operations=1)
        with self.assertRaises(QuotaExceeded):
            quota.reserve(events=1)
        self.assertEqual({"events": 2, "artifact_bytes": 10, "active_operations": 1}, quota.usage())
        quota.release(active_operations=1)
        self.assertEqual(0, quota.usage()["active_operations"])

    def test_progressive_context_loads_only_selected_component_bodies(self) -> None:
        catalog = ContextCatalog()
        catalog.register("skill:build", kind="skill", summary="Build project", body="BUILD BODY")
        catalog.register("skill:review", kind="skill", summary="Review project", body="REVIEW SECRET BODY")
        catalog.register("tool:read", kind="tool", summary="Read files", body="READ SCHEMA")

        discovery = catalog.discovery()
        selected = catalog.select(("skill:build", "tool:read"))

        self.assertIn("Build project", discovery)
        self.assertIn("Review project", discovery)
        self.assertNotIn("BUILD BODY", discovery)
        self.assertNotIn("REVIEW SECRET BODY", discovery)
        self.assertIn("BUILD BODY", selected.text)
        self.assertIn("READ SCHEMA", selected.text)
        self.assertNotIn("REVIEW SECRET BODY", selected.text)
        self.assertEqual(("skill:build", "tool:read"), selected.selected_ids)
        with self.assertRaises(ContextSelectionError):
            catalog.select(("skill:missing",))


if __name__ == "__main__":
    unittest.main()
