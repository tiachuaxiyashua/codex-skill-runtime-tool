from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.formats.base import FormatCompilation, FormatDiagnostic
from runtime.adapters.formats.claude import ClaudeFormatAdapter
from runtime.adapters.formats.codex import CodexFormatAdapter
from runtime.ir.models import ComponentSource, WorkflowSpec
from runtime.services.discovery import MixedComponentCompiler
from runtime.services.execution_planner import ExecutionMode, plan_components


class MixedComponentTests(unittest.TestCase):
    def test_hybrid_skill_unions_claude_execution_and_codex_interface(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            claude = root / ".claude" / "skills" / "build"; claude.mkdir(parents=True)
            (claude / "SKILL.md").write_text("---\nname: build\ncontext: fork\nallowed-tools: [Read]\n---\nBuild", encoding="utf-8")
            codex = root / "skills" / "build"; (codex / "agents").mkdir(parents=True)
            (codex / "SKILL.md").write_text("---\nname: build\ndescription: Build\n---\nBuild", encoding="utf-8")
            (codex / "agents" / "openai.yaml").write_text("interface:\n  display_name: Build UI\n  short_description: Build\n", encoding="utf-8")

            compilation = MixedComponentCompiler().compile((
                ClaudeFormatAdapter().compile_root(root), CodexFormatAdapter().compile_root(root),
            ))

        build = next(item for item in compilation.components if item.name == "build")
        self.assertEqual("Build UI", build.attributes["interface"]["display_name"])
        self.assertEqual("fork", build.invocation_policy["context"])
        self.assertEqual({"claude", "codex"}, {source.format for source in build.sources})
        self.assertEqual((), compilation.diagnostics)

    def test_hybrid_component_is_plannable_on_codex_claude_and_standalone_hosts(self) -> None:
        component = WorkflowSpec(
            name="hybrid", instructions="Run", invocation_policy={"context": "fork"},
            attributes={"interface": {"display_name": "Hybrid"}},
        )
        compilation = MixedComponentCompiler().compile((
            FormatCompilation((component,), (), source_snapshot_hash="hybrid"),
        ))
        hosts = {
            "codex": {"workflow.instructions", "codex.interface"},
            "claude": {"workflow.instructions", "claude.context"},
            "standalone": {"workflow.instructions"},
        }
        runtime = {"claude.context", "codex.interface"}

        plans = {
            name: plan_components(
                compilation, native_capabilities=capabilities,
                runtime_capabilities=runtime,
            ).entries[0]
            for name, capabilities in hosts.items()
        }

        self.assertEqual(
            {("claude.context", "codex.interface", "workflow.instructions")},
            {entry.required for entry in plans.values()},
        )
        self.assertTrue(all(entry.mode is not ExecutionMode.UNSUPPORTED for entry in plans.values()))

    def test_conflict_is_stable_and_plan_snapshot_is_deterministic(self) -> None:
        inputs = (
            FormatCompilation((WorkflowSpec(name="build", namespace="claude", attributes={"model": "claude-model"}),), (), source_snapshot_hash="a"),
            FormatCompilation((WorkflowSpec(name="build", namespace="codex", attributes={"model": "codex-model"}),), (), source_snapshot_hash="b"),
        )
        compiler = MixedComponentCompiler()
        forward = compiler.compile(inputs)
        reverse = compiler.compile(tuple(reversed(inputs)))

        self.assertEqual(forward.diagnostics, reverse.diagnostics)
        self.assertEqual("attributes.model", forward.diagnostics[0].path)
        plan = plan_components(
            forward,
            native_capabilities={"codex.interface"},
            runtime_capabilities={"claude.context", "workflow.instructions"},
        )
        self.assertEqual((), plan.entries)
        self.assertEqual(plan.snapshot_hash, plan_components(
            forward, native_capabilities={"codex.interface"},
            runtime_capabilities={"claude.context", "workflow.instructions"},
        ).snapshot_hash)

    def test_format_diagnostics_are_not_dropped_by_mixed_compiler(self) -> None:
        compilation = FormatCompilation(
            (), (), (FormatDiagnostic("MISSING_COMPONENT_PATH", ".codex-plugin/plugin.json", "hooks path is missing"),),
            source_snapshot_hash="source",
        )

        result = MixedComponentCompiler().compile((compilation,))

        self.assertEqual("MISSING_COMPONENT_PATH", result.format_diagnostics[0].code)

    def test_disabled_component_is_never_scheduled_for_execution(self) -> None:
        source = ComponentSource("codex", "skills/build/SKILL.md", "user", "0.142.4", 10, False)
        compilation = MixedComponentCompiler().compile((FormatCompilation((
            WorkflowSpec(name="build", namespace="codex", instructions="Build", sources=(source,)),
        ), (), source_snapshot_hash="disabled"),))

        plan = plan_components(
            compilation, native_capabilities={"workflow.instructions"}, runtime_capabilities=set(),
        )

        self.assertEqual(ExecutionMode.UNSUPPORTED, plan.entries[0].mode)
        self.assertEqual(("component.enabled",), plan.entries[0].missing)

    def test_execution_plan_distinguishes_required_and_optional_capability_paths(self) -> None:
        components = (
            WorkflowSpec(name="native", instructions="run", attributes={
                "requirements": {"required": ["workflow.instructions"]},
            }),
            WorkflowSpec(name="runtime", instructions="run", attributes={
                "requirements": {"required": ["runtime.tool"]},
            }),
            WorkflowSpec(name="degraded", instructions="run", attributes={
                "requirements": {
                    "required": ["runtime.tool"], "optional": ["native.browser"],
                },
            }),
            WorkflowSpec(name="unsupported", instructions="run", attributes={
                "requirements": {"required": ["native.computer"]},
            }),
        )
        compilation = MixedComponentCompiler().compile((
            FormatCompilation(components, (), source_snapshot_hash="requirements"),
        ))

        plan = plan_components(
            compilation,
            native_capabilities={"workflow.instructions"},
            runtime_capabilities={"runtime.tool"},
        )
        by_name = {entry.name: entry for entry in plan.entries}

        self.assertEqual(ExecutionMode.NATIVE, by_name["native"].mode)
        self.assertEqual(ExecutionMode.RUNTIME, by_name["runtime"].mode)
        self.assertEqual(ExecutionMode.DEGRADED, by_name["degraded"].mode)
        self.assertEqual(("native.browser",), by_name["degraded"].missing)
        self.assertEqual(ExecutionMode.UNSUPPORTED, by_name["unsupported"].mode)
        self.assertEqual(("native.computer",), by_name["unsupported"].missing)


if __name__ == "__main__":
    unittest.main()
