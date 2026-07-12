#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_ROOT = PROJECT_ROOT / "codex-skill-runtime-core"
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.services.context_assembler import ContextAssembler
from runtime.services.result_compression import ResultCompressor
from runtime.services.runtime_mcp_server import ReferenceBackend, RuntimeMcpService
from runtime.state.database import StateDatabase


THRESHOLDS = {
    "dispatch_p95_ms": 50.0,
    "events_p95_ms": 100.0,
    "context_reduction_ratio": 0.50,
    "compression_savings_ratio": 0.30,
}


def run_benchmark(corpus_path: Path = None) -> dict:
    corpus_path = corpus_path or PROJECT_ROOT / "benchmarks/corpus/runtime-performance.json"
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    result_payload = dict(corpus["result"])
    result_payload["rows"] = [{"id": index, "value": "x" * 100} for index in range(200)]

    with tempfile.TemporaryDirectory() as raw_tmp:
        service = RuntimeMcpService(StateDatabase(Path(raw_tmp)), ReferenceBackend(), runtime_id="benchmark")
        dispatch = []
        for _ in range(500):
            started = time.perf_counter()
            service.discover()
            dispatch.append((time.perf_counter() - started) * 1000)
        session = service.start(component="reference", prompt="benchmark", host="benchmark",
                                thread_id="thread", lineage=())
        for index in range(1000):
            service._append_event(session.id, "progress", {"index": index})
        event_times = []
        for _ in range(100):
            started = time.perf_counter()
            page = service.events(session.id, after_cursor=0, limit=1000)
            event_times.append((time.perf_counter() - started) * 1000)
        event_count = len(page.items)

    metric = ContextAssembler(context_window=10000, reserved_output=500).benchmark_incremental(
        corpus["context_prompts"], native_conversation_id="native",
    )
    compressed = ResultCompressor(min_bytes=1, target_bytes=1500).compress(result_payload)
    semantic_ok = all(compressed.value.get(key) == result_payload[key]
                      for key in ("status", "error", "path", "count"))
    values = {
        "dispatch_p50_ms": statistics.median(dispatch),
        "dispatch_p95_ms": _percentile(dispatch, 0.95),
        "events_p50_ms": statistics.median(event_times),
        "events_p95_ms": _percentile(event_times, 0.95),
        "event_count": event_count,
        "context_reduction_ratio": metric.reduction_ratio,
        "compression_savings_ratio": compressed.savings_ratio,
        "compression_semantic_ok": semantic_ok,
    }
    checks = {
        "dispatch": values["dispatch_p95_ms"] < THRESHOLDS["dispatch_p95_ms"],
        "events": values["events_p95_ms"] < THRESHOLDS["events_p95_ms"] and event_count == 1000,
        "context": values["context_reduction_ratio"] >= THRESHOLDS["context_reduction_ratio"],
        "compression": values["compression_savings_ratio"] >= THRESHOLDS["compression_savings_ratio"]
                       and semantic_ok,
    }
    return {"passed": all(checks.values()), "thresholds": THRESHOLDS, "values": values, "checks": checks}


def _percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--compare-baseline", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    result = run_benchmark()
    text = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
