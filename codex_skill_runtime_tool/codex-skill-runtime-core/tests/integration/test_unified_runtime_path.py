from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.hosts.base import HostCapabilities, HostSession, HostTurnResult
from runtime.runtime import CodexSkillRuntime
from runtime.services.conversations import ConversationService
from runtime.services.host_executor import HostConversationExecutor
from runtime.services.observability import ObservabilityService
from runtime.services.tool_execution import RegistryToolExecutor
from runtime.services.execution_outcomes import OutcomeSurfaceService
from runtime.state.database import StateDatabase


class StrictHost:
    def __init__(self) -> None:
        self.starts = 0
        self.turns = []

    def capabilities(self):
        return HostCapabilities("strict-host", "1", frozenset({"start", "resume", "turn", "cancel"}))

    def start(self, configuration):
        self.starts += 1
        return HostSession("strict-host", "native-strict", configuration.get("model"), "fake",
                           configuration=dict(configuration))

    def resume(self, session): return session
    def fork(self, session): return session
    def steer(self, session, native_turn_id, text): raise NotImplementedError
    def interrupt(self, session, native_turn_id): return None

    def turn(self, session, request):
        self.turns.append((session.native_session_id, request.text))
        callback = request.metadata.get("_runtime_on_turn_started")
        if callback:
            callback(f"turn-{len(self.turns)}")
        if len(self.turns) == 1:
            text = json.dumps({
                "status": "action_required", "summary": "read", "final": "",
                "actions": [{"tool": "read_file", "parameters": {"path": "fixture.txt"}}],
            })
        else:
            text = json.dumps({"status": "final", "summary": "done", "actions": [],
                               "final": "UNIFIED_DONE"})
        return HostTurnResult(session, f"turn-{len(self.turns)}", "SUCCESS", text)


class NestedAgentHost(StrictHost):
    def turn(self, session, request):
        self.turns.append((session.native_session_id, request.text))
        callback = request.metadata.get("_runtime_on_turn_started")
        if callback:
            callback(f"turn-{len(self.turns)}")
        responses = [
            {
                "status": "action_required",
                "summary": "delegate",
                "final": "",
                "actions": [{
                    "tool": "task",
                    "parameters": {
                        "agent": "child",
                        "purpose": "Read the fixture",
                        "prompt": "Read fixture.txt and return its content.",
                    },
                }],
            },
            {
                "status": "action_required",
                "summary": "read",
                "final": "",
                "actions": [{"tool": "read_file", "parameters": {"path": "fixture.txt"}}],
            },
            {"status": "final", "summary": "child done", "actions": [], "final": "CHILD_DONE"},
            {"status": "final", "summary": "outer done", "actions": [], "final": "OUTER_DONE"},
        ]
        return HostTurnResult(
            session,
            f"turn-{len(self.turns)}",
            "SUCCESS",
            json.dumps(responses[len(self.turns) - 1]),
        )


class RecursiveAgentHost(StrictHost):
    def turn(self, session, request):
        self.turns.append((session.native_session_id, request.text))
        callback = request.metadata.get("_runtime_on_turn_started")
        if callback:
            callback(f"turn-{len(self.turns)}")
        if len(self.turns) <= 6:
            target = "child" if len(self.turns) % 2 else "outer"
            response = {
                "status": "action_required",
                "summary": "delegate again",
                "final": "",
                "actions": [{
                    "tool": "task",
                    "parameters": {"agent": target, "purpose": "recurse", "prompt": "delegate again"},
                }],
            }
        else:
            response = {"status": "final", "summary": "late final", "actions": [], "final": "TOO_DEEP"}
        return HostTurnResult(session, f"turn-{len(self.turns)}", "SUCCESS", json.dumps(response))


class UnifiedRuntimePathTests(unittest.TestCase):
    def _runtime(self, root, host):
        database = StateDatabase(root / "state")
        observability = ObservabilityService(database)
        executor = HostConversationExecutor(
            ConversationService(database, {"strict-host": host}),
            host_name="strict-host", provider_name="fake", model="model",
            observability=observability,
        )
        composition = type("Composition", (), {
            "close": lambda self: None,
            "observability": observability,
            "wrap_tool_executor": lambda self, legacy: RegistryToolExecutor(
                legacy, observability=observability,
            ),
        })()
        return CodexSkillRuntime(
            project_root=root, codex=executor, assume_yes=True,
            additional_dirs=[root], tool_executor_wrapper=composition.wrap_tool_executor,
            composition=composition,
        )

    def test_agent_hook_runner_uses_isolated_agent_task_and_preserves_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            runtime = self._runtime(root, StrictHost())
            session = runtime._new_session("agent-hook")
            calls = []

            def run_agent_task(**kwargs):
                calls.append(kwargs)
                return SimpleNamespace(
                    returncode=0,
                    last_message='{\"decision\":\"allow\",\"reason\":\"verified\"}',
                    stderr_path=root / "missing-stderr.txt",
                )

            runtime._run_agent_task = run_agent_task
            completed = runtime.hooks.agent_runner(
                "reviewer", "check the outcome", {"hook_event_name": "Stop"},
                session, root, 7,
            )
            child_metadata = dict(calls[0]["session"].metadata)
            persisted_child = calls[0]["session"].repository.get_session(calls[0]["session"].id)

        self.assertEqual(0, completed.returncode)
        self.assertEqual("reviewer", calls[0]["agent_name"])
        self.assertNotEqual(session.id, calls[0]["session"].id)
        self.assertEqual(session.id, child_metadata["parent_session_id"])
        self.assertEqual(session.id, persisted_child["metadata"]["parent_session_id"])
        self.assertEqual("done", persisted_child["status"])
        self.assertEqual(7, calls[0]["timeout_seconds"])
        self.assertTrue(calls[0]["hook_recursion_guard"])
        self.assertIn("check the outcome", calls[0]["inputs"])
        self.assertEqual('{\"decision\":\"allow\",\"reason\":\"verified\"}', completed.stdout)

    def test_strict_skill_uses_one_host_conversation_and_registry_tools(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "fixture.txt").write_text("fixture-content", encoding="utf-8")
            skill_dir = root / ".claude" / "skills" / "unified"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: unified\ndescription: unified runtime fixture\nallowed-tools:\n  - Read\n---\n"
                "Read fixture.txt and report completion.\n",
                encoding="utf-8",
            )
            host = StrictHost()
            runtime = self._runtime(root, host)
            executor = runtime.codex

            previous = os.environ.get("SKILL_RUNTIME_MEMORY_SIDE_QUERY")
            os.environ["SKILL_RUNTIME_MEMORY_SIDE_QUERY"] = "off"
            try:
                result = runtime.run_strict_skill("unified", "run", max_steps=3)
            finally:
                if previous is None:
                    os.environ.pop("SKILL_RUNTIME_MEMORY_SIDE_QUERY", None)
                else:
                    os.environ["SKILL_RUNTIME_MEMORY_SIDE_QUERY"] = previous
            events = result.session.repository.list_events(result.session.id)
            memory_summary = result.session.path("session-memory/summary.md").read_text(encoding="utf-8")
            trace = runtime.composition.observability.trace_for_session(result.session.id)
            primary_message = result.primary.last_message

        self.assertEqual(0, result.exit_code)
        self.assertEqual("UNIFIED_DONE", json.loads(primary_message)["final"])
        self.assertEqual("PASS", result.gates[0].status)
        self.assertEqual(1, host.starts)
        self.assertEqual(["native-strict", "native-strict"], [item[0] for item in host.turns])
        self.assertTrue(any(item["type"] == "runtime.tool" for item in events),
                        [item["type"] for item in events])
        self.assertTrue(executor.conversation_id(result.session.id))
        self.assertIn("type=skill name=/unified status=done", memory_summary)
        self.assertNotIn("type=skill name=/unified status=running", memory_summary)
        self.assertTrue(any(item.kind == "provider" for item in trace.spans))
        self.assertTrue(any(item.kind == "tool" for item in trace.spans))
        provider_spans = [item for item in trace.spans if item.kind == "provider"]
        self.assertTrue(all(item.attributes["usage_status"] == "unknown" for item in provider_spans))
        self.assertEqual({}, trace.usage)

    def test_runtime_bridge_uses_strict_action_loop_and_registry_tools(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "fixture.txt").write_text("fixture-content", encoding="utf-8")
            skill_dir = root / ".claude" / "skills" / "unified"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: unified\ndescription: fixture\nallowed-tools:\n  - Read\n---\nRead fixture.\n",
                encoding="utf-8",
            )
            host = StrictHost()
            runtime = self._runtime(root, host)
            with patch.dict(os.environ, {"SKILL_RUNTIME_MEMORY_SIDE_QUERY": "off"}):
                result = runtime.run_skill_bridge("unified", "run", "bridge-1")
            events = result.session.repository.list_events(result.session.id)
            primary_message = result.primary.last_message

        self.assertEqual(0, result.exit_code)
        self.assertEqual("UNIFIED_DONE", json.loads(primary_message)["final"])
        self.assertEqual(2, len(host.turns))
        self.assertTrue(any(item["type"] == "runtime.tool" for item in events), events)

    def test_direct_agent_uses_strict_action_loop_and_registry_tools(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "fixture.txt").write_text("fixture-content", encoding="utf-8")
            agent_dir = root / ".claude" / "agents"
            agent_dir.mkdir(parents=True)
            (agent_dir / "reader.md").write_text(
                "---\nname: reader\ntools:\n  - Read\n---\nRead the requested file.\n",
                encoding="utf-8",
            )
            host = StrictHost()
            runtime = self._runtime(root, host)
            with patch.dict(os.environ, {"SKILL_RUNTIME_MEMORY_SIDE_QUERY": "off"}):
                result = runtime.run_agent("reader", "Read fixture.txt")
            events = result.session.repository.list_events(result.session.id)
            primary_message = result.primary.last_message

        self.assertEqual(0, result.exit_code)
        self.assertEqual("UNIFIED_DONE", json.loads(primary_message)["final"])
        self.assertEqual(2, len(host.turns))
        self.assertEqual(1, host.starts)
        self.assertTrue(any(item["type"] == "runtime.tool" for item in events))

    def test_nested_agent_keeps_structured_tool_execution(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "fixture.txt").write_text("fixture-content", encoding="utf-8")
            agent_dir = root / ".claude" / "agents"
            agent_dir.mkdir(parents=True)
            (agent_dir / "outer.md").write_text(
                "---\nname: outer\ntools:\n  - Task\n---\nDelegate file reading to child.\n",
                encoding="utf-8",
            )
            (agent_dir / "child.md").write_text(
                "---\nname: child\ntools:\n  - Read\n---\nRead the requested file.\n",
                encoding="utf-8",
            )
            host = NestedAgentHost()
            runtime = self._runtime(root, host)
            with patch.dict(os.environ, {"SKILL_RUNTIME_MEMORY_SIDE_QUERY": "off"}):
                result = runtime.run_agent("outer", "Delegate fixture.txt")
            events = result.session.repository.list_events(result.session.id)
            primary_message = result.primary.last_message
            tree = json.loads(result.session.path("task-tree.json").read_text(encoding="utf-8"))
            prompt_paths = [
                node["evidence"].get("prompt")
                for node in tree["nodes"]
                if node["type"] == "agent" and node["evidence"].get("prompt")
            ]
            prompt_paths_exist = all(Path(path).is_file() for path in prompt_paths)

        self.assertEqual(0, result.exit_code)
        self.assertEqual(
            "OUTER_DONE",
            json.loads(primary_message)["final"],
            {"turns": host.turns, "events": events, "last_message": primary_message},
        )
        self.assertEqual(4, len(host.turns))
        runtime_tools = [item for item in events if item["type"] == "runtime.tool"]
        self.assertEqual(2, len(runtime_tools), runtime_tools)
        self.assertEqual(len(prompt_paths), len(set(prompt_paths)), prompt_paths)
        self.assertTrue(prompt_paths_exist, prompt_paths)

    def test_nested_agent_depth_limit_fails_closed_and_propagates(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            agent_dir = root / ".claude" / "agents"
            agent_dir.mkdir(parents=True)
            for name in ("outer", "child"):
                (agent_dir / f"{name}.md").write_text(
                    f"---\nname: {name}\ntools:\n  - Task\n---\nDelegate recursively.\n",
                    encoding="utf-8",
                )
            host = RecursiveAgentHost()
            runtime = self._runtime(root, host)
            with patch.dict(os.environ, {"SKILL_RUNTIME_MEMORY_SIDE_QUERY": "off"}):
                result = runtime.run_agent("outer", "recurse")
            events = result.session.repository.list_events(result.session.id)
            tree = json.loads(result.session.path("task-tree.json").read_text(encoding="utf-8"))

        self.assertNotEqual(0, result.exit_code)
        agent_nodes = [node for node in tree["nodes"] if node["type"] == "agent"]
        self.assertLessEqual(len(agent_nodes), 5, agent_nodes)
        self.assertTrue(
            any(
                item["type"] == "runtime.tool"
                and item["payload"].get("tool") == "task"
                and item["payload"].get("status") == "ERROR"
                for item in events
            ),
            events,
        )

    def test_strict_failure_is_persisted_for_cli_api_and_ui_surfaces(self) -> None:
        class ToolFailureHost(StrictHost):
            def turn(self, session, request):
                self.turns.append((session.native_session_id, request.text))
                callback = request.metadata.get("_runtime_on_turn_started")
                if callback:
                    callback(f"turn-{len(self.turns)}")
                response = ({
                    "status": "action_required", "summary": "fail", "final": "",
                    "actions": [{"tool": "bash", "parameters": {"command": "exit 7"}}],
                } if len(self.turns) == 1 else {
                    "status": "final", "summary": "claimed", "actions": [], "final": "CLAIMED_SUCCESS",
                })
                return HostTurnResult(session, f"turn-{len(self.turns)}", "SUCCESS", json.dumps(response))

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            skill_dir = root / ".claude" / "skills" / "failure"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: failure\ndescription: fail closed\nallowed-tools:\n  - Bash\n---\nRun.\n",
                encoding="utf-8",
            )
            runtime = self._runtime(root, ToolFailureHost())
            with patch.dict(os.environ, {"SKILL_RUNTIME_MEMORY_SIDE_QUERY": "off"}):
                result = runtime.run_strict_skill("failure", "run", max_steps=2)
            surfaces = OutcomeSurfaceService(result.session.repository.database)

            cli = surfaces.cli(result.session.id)
            api = surfaces.api(result.session.id)
            ui = surfaces.ui(result.session.id)

        self.assertNotEqual(0, result.exit_code)
        self.assertEqual("FAILED", cli["outcome"]["status"])
        self.assertEqual(cli["outcome"], api["outcome"])
        self.assertEqual(api["outcome"], ui["outcome"])
        self.assertEqual("FAIL", api["gate"])

    def test_ordinary_skill_summary_is_terminal_before_projection(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            skill_dir = root / ".claude" / "skills" / "unified"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: unified\ndescription: fixture\n---\nRun.\n", encoding="utf-8",
            )
            runtime = self._runtime(root, StrictHost())
            result = runtime.run_skill("unified", "run")
            summary = result.session.path("session-memory/summary.md").read_text(encoding="utf-8")

        self.assertEqual(0, result.exit_code)
        self.assertIn("type=skill name=/unified status=done", summary)

    def test_chat_loop_reaches_terminal_without_stale_skill_node_reference(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "fixture.txt").write_text("fixture-content", encoding="utf-8")
            runtime = self._runtime(root, StrictHost())
            result = runtime.run_chat_loop("read fixture", max_steps=3)
            summary = result.session.path("session-memory/summary.md").read_text(encoding="utf-8")

        self.assertEqual(0, result.exit_code)
        self.assertIn("type=chat name=Chat turn status=done", summary)

    def test_runtime_resume_reuses_prior_native_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            skill_dir = root / ".claude" / "skills" / "unified"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: unified\ndescription: fixture\n---\nRun.\n", encoding="utf-8",
            )
            host = StrictHost()
            runtime = self._runtime(root, host)
            initial = runtime.run_skill("unified", "first")
            initial_conversation = runtime.codex.conversation_id(initial.session.id)
            resumed = runtime.resume_session(initial.session.id, "continue")

        self.assertEqual(0, resumed.exit_code)
        self.assertEqual(1, host.starts)
        self.assertEqual(initial_conversation, runtime.codex.conversation_id(resumed.session.id))
        self.assertNotIn("Runtime Transcript Replay", host.turns[-1][1])

    def test_chat_resume_reuses_prior_native_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            (root / "fixture.txt").write_text("fixture-content", encoding="utf-8")
            host = StrictHost()
            runtime = self._runtime(root, host)
            initial = runtime.run_chat_loop("first", max_steps=3)
            initial_conversation = runtime.codex.conversation_id(initial.session.id)
            resumed = runtime.run_chat_loop("continue", max_steps=3, resume_from=initial.session.id)

        self.assertEqual(0, resumed.exit_code)
        self.assertEqual(1, host.starts)
        self.assertEqual(initial_conversation, runtime.codex.conversation_id(resumed.session.id))
        self.assertNotIn("Runtime Transcript Replay", host.turns[-1][1])


if __name__ == "__main__":
    unittest.main()
