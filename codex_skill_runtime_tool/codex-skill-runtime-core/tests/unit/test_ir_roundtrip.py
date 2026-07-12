from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.ir.models import (
    AgentSpec,
    ArtifactRecord,
    AutomationSpec,
    ChannelSpec,
    CompatibilityReport,
    ComponentSource,
    EvidenceRecord,
    ExecutionOutcomeSpec,
    GoalSpec,
    HookSpec,
    ItemSpec,
    ModelCapabilities,
    ModelRequirement,
    MonitorSpec,
    PluginSpec,
    RuntimeEvent,
    SessionSpec,
    TeamSpec,
    ThreadSpec,
    ToolProviderSpec,
    ToolSpec,
    TurnSpec,
    WorkflowGraph,
    WorkflowSpec,
)
from runtime.ir.schema import IRValidationError, canonical_hash, canonical_json, from_dict, to_dict


IR_TYPES = (
    WorkflowSpec,
    WorkflowGraph,
    AgentSpec,
    TeamSpec,
    GoalSpec,
    MonitorSpec,
    ChannelSpec,
    AutomationSpec,
    PluginSpec,
    HookSpec,
    ToolSpec,
    ToolProviderSpec,
    ModelRequirement,
    ModelCapabilities,
    SessionSpec,
    ThreadSpec,
    TurnSpec,
    ItemSpec,
    RuntimeEvent,
    ArtifactRecord,
    EvidenceRecord,
    ExecutionOutcomeSpec,
    CompatibilityReport,
)


class RuntimeIRRoundTripTests(unittest.TestCase):
    def test_every_stable_type_round_trips_losslessly(self) -> None:
        source = ComponentSource(
            format="fixture",
            file="fixtures/component.json",
            scope="project",
            version="1.0",
            priority=20,
            enabled=True,
        )
        for ir_type in IR_TYPES:
            with self.subTest(ir_type=ir_type.__name__):
                value = ir_type(
                    name="Example Component",
                    namespace="acme.tools",
                    attributes={"enabled": True, "nested": {"count": 2}, "items": ["a", "b"]},
                    sources=(source,),
                    extensions={"acme": {"futureField": [1, {"ok": True}]}},
                )

                encoded = to_dict(value)
                decoded = from_dict(json.loads(json.dumps(encoded)))

                self.assertEqual(value, decoded)
                self.assertEqual("runtime-ir/v1", encoded["schema_version"])
                self.assertEqual(canonical_json(value), canonical_json(decoded))
                self.assertEqual(canonical_hash(value), canonical_hash(decoded))

    def test_unknown_top_level_field_is_rejected_with_context(self) -> None:
        value = WorkflowSpec(name="build")
        payload = to_dict(value)
        payload["future"] = "must live under extensions"

        with self.assertRaisesRegex(IRValidationError, r"unknown top-level field.*future"):
            from_dict(payload)

    def test_non_json_extension_is_rejected_instead_of_stringified(self) -> None:
        value = WorkflowSpec(name="build", extensions={"acme": {"bad": object()}})

        with self.assertRaisesRegex(IRValidationError, r"extensions\.acme\.bad"):
            canonical_json(value)

    def test_source_round_trip_preserves_provenance_fields(self) -> None:
        source = ComponentSource(
            format="claude",
            file=".claude/skills/build/SKILL.md",
            scope="project",
            version="2.1.177",
            priority=30,
            enabled=False,
            extensions={"claude": {"origin": "plugin"}},
        )
        decoded = ComponentSource.from_dict(source.to_dict())

        self.assertEqual(source, decoded)

    def test_kind_specific_tuple_fields_round_trip_as_tuples(self) -> None:
        value = AgentSpec(
            name="reviewer",
            tools=("shell", "mcp"),
            skills=("review",),
            mcp_servers=("docs",),
        )

        decoded = from_dict(to_dict(value))

        self.assertEqual(value, decoded)
        self.assertIsInstance(decoded.tools, tuple)


if __name__ == "__main__":
    unittest.main()
