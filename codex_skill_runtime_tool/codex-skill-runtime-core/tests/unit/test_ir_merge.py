from __future__ import annotations

import itertools
import sys
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.ir.merge import canonical_identity, merge_components
from runtime.ir.models import AgentSpec, ComponentSource, PluginSpec, WorkflowSpec
from runtime.ir.schema import canonical_hash, canonical_json


class RuntimeIRMergeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.claude = ComponentSource("claude", ".claude/skills/build/SKILL.md", "project", "2.1.177", 30)
        self.codex = ComponentSource("codex", "skills/build/SKILL.md", "user", "0.142.4", 20)
        self.runtime = ComponentSource("runtime", "runtime/components/build.json", "project", "v1", 10)

    def test_identity_is_canonical(self) -> None:
        self.assertEqual(
            "workflow:acme-tools:build-release",
            canonical_identity(" Workflow ", "Acme.Tools", " Build Release "),
        )

    def test_permutations_produce_same_component_hash_and_source_order(self) -> None:
        declarations = (
            WorkflowSpec(
                name="build",
                namespace="acme",
                attributes={"tools": ["shell"], "settings": {"timeout": 30}},
                sources=(self.claude,),
                extensions={"claude": {"context": "fork"}},
            ),
            WorkflowSpec(
                name="build",
                namespace="acme",
                attributes={"tools": ["mcp", "shell"], "settings": {"retries": 2}},
                sources=(self.codex,),
                extensions={"codex": {"interface": "openai.yaml"}},
            ),
            WorkflowSpec(
                name="build",
                namespace="acme",
                attributes={"tools": ["browser"]},
                sources=(self.runtime, self.claude),
            ),
        )
        snapshots = set()
        for order in itertools.permutations(declarations):
            result = merge_components(order)
            self.assertTrue(result.ok, result.diagnostics)
            self.assertIsNotNone(result.component)
            snapshots.add((canonical_json(result.component), canonical_hash(result.component)))

        self.assertEqual(1, len(snapshots))
        merged = merge_components(declarations).component
        assert merged is not None
        self.assertEqual(["browser", "mcp", "shell"], merged.attributes["tools"])
        self.assertEqual({"retries": 2, "timeout": 30}, merged.attributes["settings"])
        self.assertEqual((self.claude, self.codex, self.runtime), merged.sources)

    def test_scalar_conflict_is_stable_and_never_first_wins(self) -> None:
        left = WorkflowSpec(name="build", attributes={"model": "alpha"}, sources=(self.claude,))
        right = WorkflowSpec(name="build", attributes={"model": "beta"}, sources=(self.codex,))

        forward = merge_components((left, right))
        reverse = merge_components((right, left))

        self.assertFalse(forward.ok)
        self.assertIsNone(forward.component)
        self.assertEqual(forward.diagnostics, reverse.diagnostics)
        diagnostic = forward.diagnostics[0]
        self.assertEqual("CONFLICT", diagnostic.code)
        self.assertEqual("attributes.model", diagnostic.path)
        self.assertEqual(("alpha", "beta"), diagnostic.values)
        self.assertEqual("workflow:default:build", diagnostic.identity)
        self.assertEqual(2, len(diagnostic.sources))

    def test_different_identities_are_rejected(self) -> None:
        result = merge_components((WorkflowSpec(name="a"), WorkflowSpec(name="b")))

        self.assertFalse(result.ok)
        self.assertIsNone(result.component)
        self.assertEqual("IDENTITY_MISMATCH", result.diagnostics[0].code)

    def test_unset_defaults_do_not_conflict_with_declared_values(self) -> None:
        unset = PluginSpec(name="bundle", sources=(self.runtime,))
        declared = PluginSpec(name="bundle", version="1.2.3", install_state="enabled", sources=(self.claude,))

        result = merge_components((unset, declared))

        self.assertTrue(result.ok, result.diagnostics)
        assert result.component is not None
        self.assertEqual("1.2.3", result.component.version)
        self.assertEqual("enabled", result.component.install_state)

    def test_kind_specific_tuple_fields_remain_tuples_after_union(self) -> None:
        left = AgentSpec(name="reviewer", tools=("shell",), sources=(self.claude,))
        right = AgentSpec(name="reviewer", tools=("mcp", "shell"), sources=(self.codex,))

        result = merge_components((left, right))

        self.assertTrue(result.ok, result.diagnostics)
        assert result.component is not None
        self.assertEqual(("mcp", "shell"), result.component.tools)
        self.assertIsInstance(result.component.tools, tuple)


if __name__ == "__main__":
    unittest.main()
