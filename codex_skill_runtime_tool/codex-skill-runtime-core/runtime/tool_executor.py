from __future__ import annotations

import glob as glob_module
import fnmatch
import json
import os
import re
import shlex
import signal
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from .bridge import LocalBridge
from .capabilities import discover_capabilities
from .compat import model_invocable
from .hooks import HookDispatcher, PermissionDecision, hook_block_reason, hook_updated_input
from .ide import IDESelection, ide_context, run_lsp_command, write_ide_diagnostics, write_ide_selection
from .large_results import compact_tool_result
from .loaders import SkillRepositoryLoader
from .mcp import MCPBridgeError, MCPServerConfig, authenticate_mcp_server, call_mcp_tool, list_mcp_resources, read_mcp_resource
from .memory import agent_memory_context, read_project_memory, record_asset, write_agent_memory, write_project_memory
from .plan_state import enter_plan_mode, exit_plan_mode, verify_plan_execution
from .prompts import render_markdown_body
from .questions import record_pending_question
from .reference_tools import (
    append_session_record,
    bounded_sleep,
    create_cron,
    create_worktree,
    delete_cron,
    delete_named_state,
    edit_notebook,
    exit_worktree,
    list_cron,
    load_named_state,
    register_user_file,
    snip_file,
    start_cron_timer,
    upsert_named_state,
)
from .session import RuntimeSession
from .session_memory import maybe_update_session_memory
from .task_list import create_task as create_list_task
from .task_list import get_task as get_list_task
from .task_list import list_tasks as list_list_tasks
from .task_list import update_task as update_list_task
from .terminal import persist_terminal_capture, run_powershell, run_python_repl, run_terminal_capture
from .tool_search import search_runtime_tools
from .tool_transcript import append_tool_transcript
from .voice import VoiceRuntime, session_text, voice_context
from .web_browser import LightweightBrowser
from .workers import WorkerRegistry


TaskRunner = Callable[[str, str, str], str]


@dataclass
class ToolResult:
    tool: str
    status: str
    summary: str
    data: dict[str, Any]


class ToolExecutionError(RuntimeError):
    pass


def _decoded_process_output(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _run_shell_command(command: str, *, cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
    process_options: dict[str, Any] = {}
    if os.name == "nt":
        process_options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        process_options["start_new_session"] = True
    process = subprocess.Popen(
        command,
        cwd=str(cwd),
        shell=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **process_options,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                check=False,
            )
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        stdout, stderr = process.communicate()
        raise subprocess.TimeoutExpired(
            command,
            timeout,
            output=stdout if stdout else exc.output,
            stderr=stderr if stderr else exc.stderr,
        ) from exc
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


class ToolExecutor:
    def __init__(
        self,
        *,
        project_root: Path,
        hooks: HookDispatcher,
        session: RuntimeSession,
        assume_yes: bool,
        task_runner: TaskRunner | None = None,
        allowed_tools: Any = None,
        plugin_root: Path | None = None,
        additional_dirs: list[Path] | None = None,
        invocation_arguments: str = "",
        worker_registry: WorkerRegistry | None = None,
        agent_mcp_servers: list[MCPServerConfig] | None = None,
        agent_name: str = "main-session",
        agent_memory_scope: str | None = None,
    ) -> None:
        self.project_root = project_root.resolve()
        self.hooks = hooks
        self.session = session
        self.assume_yes = assume_yes
        self.task_runner = task_runner
        self.plugin_root = plugin_root.resolve() if plugin_root is not None else None
        self.additional_dirs = additional_dirs or []
        self.invocation_arguments = invocation_arguments
        self.worker_registry = worker_registry
        self.agent_mcp_servers = agent_mcp_servers or []
        self.agent_name = agent_name
        self.agent_memory_scope = agent_memory_scope
        self.preapproved_tools = _parse_allowed_tools(allowed_tools, plugin_root=self.plugin_root)
        self._counter = 0
        self._lock = threading.Lock()

    def execute(self, action: dict[str, Any]) -> ToolResult:
        raw_tool = str(action.get("tool", action.get("type", "")))
        tool = _normalize_tool_name(raw_tool)
        parameters = action.get("parameters")
        if parameters is None:
            parameters = {
                key: value
                for key, value in action.items()
                if key not in {"tool", "type", "reason", "description", "summary"}
            }
        if not isinstance(parameters, dict):
            raise ToolExecutionError("action parameters must be an object")
        if raw_tool.startswith("mcp__") and "tool" not in parameters:
            parameters["tool"] = raw_tool
        if tool == "plan_mode" and "operation" not in parameters and "action" not in parameters:
            operation = _plan_operation_from_raw_tool(raw_tool)
            if operation:
                parameters["operation"] = operation
        parameters = _normalize_action_parameters(tool, parameters)

        handlers = {
            "read_file": self._read_file,
            "glob": self._glob,
            "grep": self._grep,
            "write_file": self._write_file,
            "edit_file": self._edit_file,
            "multi_edit": self._multi_edit,
            "bash": self._bash,
            "powershell": self._powershell,
            "terminal_capture": self._terminal_capture,
            "repl": self._repl,
            "sleep": self._sleep,
            "task": self._task,
            "agent": self._task,
            "task_create": self._task_create,
            "task_get": self._task_get,
            "task_list": self._task_list,
            "task_output": self._task_output,
            "task_update": self._task_update,
            "ask_user_question": self._ask_user_question,
            "todo_write": self._todo_write,
            "skill": self._skill,
            "discover_skills": self._discover_skills,
            "tool_search": self._tool_search,
            "plan_mode": self._plan_mode,
            "config": self._config,
            "project_memory_read": self._project_memory_read,
            "project_memory_write": self._project_memory_write,
            "asset_register": self._asset_register,
            "capability_list": self._capability_list,
            "notebook_edit": self._notebook_edit,
            "snip": self._snip,
            "send_user_file": self._send_user_file,
            "review_artifact": self._review_artifact,
            "brief": self._brief,
            "remote_trigger": self._remote_trigger,
            "structured_output": self._structured_output,
            "workflow": self._workflow,
            "team_create": self._team_create,
            "team_delete": self._team_delete,
            "enter_worktree": self._enter_worktree,
            "exit_worktree": self._exit_worktree,
            "cron_create": self._cron_create,
            "cron_list": self._cron_list,
            "cron_delete": self._cron_delete,
            "monitor": self._monitor,
            "lsp": self._lsp,
            "web_fetch": self._web_fetch,
            "web_search": self._web_search,
            "web_browser": self._web_browser,
            "mcp": self._mcp,
            "mcp_auth": self._mcp_auth,
            "list_mcp_resources": self._list_mcp_resources,
            "read_mcp_resource": self._read_mcp_resource,
            "mcp_elicitation": self._mcp_elicitation,
            "send_message": self._send_message,
            "task_stop": self._task_stop,
            "memory_read": self._memory_read,
            "memory_write": self._memory_write,
            "bridge": self._bridge,
            "voice": self._voice,
            "ide": self._ide,
        }
        handler = handlers.get(tool)

        tool_node = self.session.start_node(
            "tool",
            tool,
            metadata={"tool": tool, "current_action": str(action.get("reason", "")), "parameters": _compact_parameters(parameters)},
        )
        self.session.event("tool.start", f"{tool}: {action.get('reason', '')}", parameters=parameters)
        if handler is None:
            result = ToolResult(tool=tool, status="ERROR", summary=f"unknown tool: {tool}", data={})
        else:
            parameters = dict(parameters)
            decision = self._permission_decision(tool, parameters)
            if decision.status in {"DENY", "ASK"}:
                status = "ERROR" if decision.status == "DENY" else "BLOCKED"
                result = ToolResult(
                    tool=tool,
                    status=status,
                    summary=decision.reason,
                    data={"permission": decision.__dict__, "preapproved_tools": sorted(self.preapproved_tools)},
                )
            else:
                pre_results = self._fire_pre_tool_hooks(tool, parameters)
                block_reason = hook_block_reason(pre_results, assume_yes=self.assume_yes)
                if block_reason is not None:
                    result = ToolResult(
                        tool=tool,
                        status="BLOCKED",
                        summary=block_reason,
                        data={"hook_results": [asdict(item) for item in pre_results]},
                    )
                else:
                    updated = hook_updated_input(pre_results)
                    if updated:
                        parameters = _apply_hook_updated_input(tool, parameters, updated)
                        decision = self._permission_decision(tool, parameters)
                        if decision.status in {"DENY", "ASK"}:
                            status = "ERROR" if decision.status == "DENY" else "BLOCKED"
                            result = ToolResult(
                                tool=tool,
                                status=status,
                                summary=decision.reason,
                                data={
                                    "permission": decision.__dict__,
                                    "preapproved_tools": sorted(self.preapproved_tools),
                                    "updated_input": updated,
                                },
                            )
                        else:
                            result = self._run_handler_with_post(tool, parameters, handler)
                    else:
                        result = self._run_handler_with_post(tool, parameters, handler)
        tool_id = self._next_tool_id()
        try:
            append_tool_transcript(
                self.session,
                event="tool_use",
                tool=tool,
                tool_id=tool_id,
                payload={"reason": action.get("reason", ""), "parameters": _compact_parameters(parameters)},
            )
        except Exception as exc:
            self.session.event("tool_transcript.error", "Failed to append tool_use transcript", error=str(exc))
        result = compact_tool_result(result, session_dir=self.session.dir, tool_id=tool_id)
        self.session.event("tool.finish", result.summary, result=asdict(result))
        try:
            append_tool_transcript(
                self.session,
                event="tool_result",
                tool=tool,
                tool_id=tool_id,
                payload=asdict(result),
            )
        except Exception as exc:
            self.session.event("tool_transcript.error", "Failed to append tool_result transcript", error=str(exc))
        result_path = self.session.write_json(f"tools/{tool_id}-{tool}.json", asdict(result))
        self.session.finish_node(
            tool_node,
            status=_status_for_tool_result(result),
            evidence={"tool_result": str(result_path), "summary": result.summary},
            metadata={"tool_id": tool_id},
        )
        try:
            maybe_update_session_memory(self.session, note=f"{tool} {result.status}: {result.summary}")
        except Exception as exc:
            self.session.event("memory.error", "Failed to update session memory after tool execution", error=str(exc))
        return result

    def _read_file(self, parameters: dict[str, Any]) -> ToolResult:
        path = self._resolve_read_path(str(parameters["path"]))
        max_chars = int(parameters.get("max_chars", 20000))
        text = path.read_text(encoding="utf-8", errors="replace")
        truncated = len(text) > max_chars
        if truncated:
            text = text[:max_chars] + "\n[TRUNCATED]\n"
        self.session.update_read_state(path, text)
        return ToolResult(
            "read_file",
            "OK",
            f"Read {path}",
            {"path": str(path), "content": text, "truncated": truncated},
        )

    def _run_handler_with_post(
        self,
        tool: str,
        parameters: dict[str, Any],
        handler: Callable[[dict[str, Any]], ToolResult],
    ) -> ToolResult:
        try:
            result = handler(parameters)
        except Exception as exc:
            data = {"error_type": type(exc).__name__}
            if isinstance(exc, subprocess.TimeoutExpired):
                data.update({
                    "error_type": "TIMEOUT",
                    "timeout_seconds": exc.timeout,
                    "stdout": _decoded_process_output(exc.stdout),
                    "stderr": _decoded_process_output(exc.stderr),
                })
            result = ToolResult(tool=tool, status="ERROR", summary=str(exc), data=data)
        if result.status == "ERROR":
            failure_results = self._fire_post_tool_failure_hooks(tool, parameters, result)
            block_reason = hook_block_reason(failure_results, assume_yes=self.assume_yes)
            if block_reason is not None:
                return ToolResult(
                    tool=tool,
                    status="BLOCKED",
                    summary=block_reason,
                    data={
                        "tool_result": asdict(result),
                        "hook_results": [asdict(item) for item in failure_results],
                    },
                )
        post_results = self._fire_post_tool_hooks(tool, parameters, result)
        block_reason = hook_block_reason(post_results, assume_yes=self.assume_yes)
        if block_reason is None:
            return result
        return ToolResult(
            tool=tool,
            status="BLOCKED",
            summary=block_reason,
            data={
                "tool_result": asdict(result),
                "hook_results": [asdict(item) for item in post_results],
            },
        )

    def _glob(self, parameters: dict[str, Any]) -> ToolResult:
        pattern = str(parameters["pattern"])
        pattern_path = Path(pattern)
        full_pattern = str(pattern_path if pattern_path.is_absolute() else self.project_root / pattern_path)
        matches = sorted(glob_module.glob(full_pattern, recursive=True))
        rel_matches = [_display_read_path(Path(match), self.project_root) for match in matches[:500]]
        return ToolResult("glob", "OK", f"Found {len(matches)} matches", {"matches": rel_matches, "total": len(matches)})

    def _grep(self, parameters: dict[str, Any]) -> ToolResult:
        pattern = str(parameters["pattern"])
        path_value = str(parameters.get("path", "."))
        root = self._resolve_read_path(path_value)
        files = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
        regex = re.compile(pattern)
        matches: list[dict[str, Any]] = []
        for path in files[:2000]:
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for index, line in enumerate(lines, start=1):
                if regex.search(line):
                    matches.append(
                        {
                            "path": _display_read_path(path, self.project_root),
                            "line": index,
                            "text": line[:1000],
                        }
                    )
                    if len(matches) >= 500:
                        break
            if len(matches) >= 500:
                break
        return ToolResult("grep", "OK", f"Found {len(matches)} matches", {"matches": matches})

    def _write_file(self, parameters: dict[str, Any]) -> ToolResult:
        path = self._resolve_write_path(str(parameters["path"]))
        content = str(parameters.get("content", ""))
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_text_lf(path, content)
        self.session.add_artifact(path, metadata={"tool": "write_file", "bytes": len(content.encode("utf-8"))})
        return ToolResult("write_file", "OK", f"Wrote {path}", {"path": str(path), "bytes": len(content.encode("utf-8"))})

    def _edit_file(self, parameters: dict[str, Any]) -> ToolResult:
        path = self._resolve_write_path(str(parameters["path"]))
        old = str(parameters["old"])
        new = str(parameters["new"])
        text = path.read_text(encoding="utf-8", errors="replace")
        if old not in text:
            raise ToolExecutionError(f"old text not found in {path}")
        updated = text.replace(old, new, 1)
        _write_text_lf(path, updated)
        self.session.add_artifact(path, metadata={"tool": "edit_file", "replacements": 1})
        return ToolResult("edit_file", "OK", f"Edited {path}", {"path": str(path), "replacements": 1})

    def _multi_edit(self, parameters: dict[str, Any]) -> ToolResult:
        path = self._resolve_write_path(str(parameters["path"]))
        edits = parameters.get("edits")
        if not isinstance(edits, list):
            raise ToolExecutionError("multi_edit requires an edits list")
        text = path.read_text(encoding="utf-8", errors="replace")
        replacements = 0
        for edit in edits:
            if not isinstance(edit, dict):
                raise ToolExecutionError("each multi_edit item must be an object")
            old = str(edit["old"])
            new = str(edit["new"])
            if old not in text:
                raise ToolExecutionError(f"old text not found in {path}: {old[:80]}")
            text = text.replace(old, new, 1)
            replacements += 1
        _write_text_lf(path, text)
        self.session.add_artifact(path, metadata={"tool": "multi_edit", "replacements": replacements})
        return ToolResult("multi_edit", "OK", f"Edited {path}", {"path": str(path), "replacements": replacements})

    def _bash(self, parameters: dict[str, Any]) -> ToolResult:
        command = str(parameters["command"])
        if self.hooks.is_denied_bash(command):
            raise ToolExecutionError(f"bash command denied by .claude/settings.json: {command}")
        completed = _run_shell_command(
            command, cwd=self.project_root, timeout=int(parameters.get("timeout", 120)),
        )
        status = "OK" if completed.returncode == 0 else "ERROR"
        return ToolResult(
            "bash",
            status,
            f"Command exited {completed.returncode}",
            {
                "command": command,
                "returncode": completed.returncode,
                "stdout": completed.stdout[-20000:],
                "stderr": completed.stderr[-20000:],
            },
        )

    def _powershell(self, parameters: dict[str, Any]) -> ToolResult:
        command = str(parameters["command"])
        if self.hooks.is_denied_bash(command):
            raise ToolExecutionError(f"PowerShell command denied by .claude/settings.json: {command}")
        result = run_powershell(command, cwd=self.project_root, timeout=int(parameters.get("timeout", 120)))
        status = "OK" if result.returncode == 0 else "ERROR"
        capture = persist_terminal_capture(self.session.dir, name="powershell", result=result)
        return ToolResult(
            "powershell",
            status,
            f"PowerShell exited {result.returncode}",
            {
                "command": result.command,
                "returncode": result.returncode,
                "stdout": result.stdout[-20000:],
                "stderr": result.stderr[-20000:],
                "capture": str(capture),
            },
        )

    def _terminal_capture(self, parameters: dict[str, Any]) -> ToolResult:
        raw_command = parameters.get("command")
        command = [str(item) for item in raw_command] if isinstance(raw_command, list) else str(raw_command or "")
        if not command:
            raise ToolExecutionError("terminal_capture requires `command`")
        if isinstance(command, str) and self.hooks.is_denied_bash(command):
            raise ToolExecutionError(f"terminal command denied by .claude/settings.json: {command}")
        result = run_terminal_capture(
            command,
            cwd=self.project_root,
            shell=str(parameters.get("shell") or "auto"),
            timeout=int(parameters.get("timeout", 120)),
        )
        capture = persist_terminal_capture(self.session.dir, name=str(parameters.get("name") or "terminal"), result=result)
        status = "OK" if result.returncode == 0 else "ERROR"
        return ToolResult(
            "terminal_capture",
            status,
            f"Terminal command exited {result.returncode}",
            {
                "command": result.command,
                "returncode": result.returncode,
                "stdout": result.stdout[-20000:],
                "stderr": result.stderr[-20000:],
                "capture": str(capture),
            },
        )

    def _repl(self, parameters: dict[str, Any]) -> ToolResult:
        language = str(parameters.get("language") or "python").strip().lower()
        code_text = str(parameters.get("code") or parameters.get("input") or "")
        if language not in {"python", "py"}:
            return ToolResult(
                "repl",
                "BLOCKED",
                f"REPL language `{language}` is not available in this runtime.",
                {"language": language},
            )
        result = run_python_repl(code_text, cwd=self.project_root)
        capture = persist_terminal_capture(self.session.dir, name="repl", result=result)
        status = "OK" if result.returncode == 0 else "ERROR"
        return ToolResult(
            "repl",
            status,
            f"Python REPL exited {result.returncode}",
            {
                "language": "python",
                "returncode": result.returncode,
                "stdout": result.stdout[-20000:],
                "stderr": result.stderr[-20000:],
                "capture": str(capture),
            },
        )

    def _sleep(self, parameters: dict[str, Any]) -> ToolResult:
        seconds = float(parameters.get("seconds", parameters.get("duration", 0)))
        result = bounded_sleep(seconds, max_seconds=float(parameters.get("max_seconds", 60)))
        return ToolResult("sleep", "OK", f"Slept {result['slept_seconds']} second(s)", result)

    def _task(self, parameters: dict[str, Any]) -> ToolResult:
        if self.worker_registry is None and self.task_runner is None:
            raise ToolExecutionError("task runner is not configured")
        agent = str(parameters.get("agent") or parameters.get("subagent_type") or "general-purpose")
        prompt = str(parameters.get("prompt", parameters.get("purpose", "")))
        purpose = str(parameters.get("purpose", "Runtime Task action"))
        name = parameters.get("name")
        background = bool(parameters.get("run_in_background", parameters.get("background", False))) or parameters.get("wait") is False
        if self.worker_registry is not None:
            record = (
                self.worker_registry.spawn_async(
                    agent=agent,
                    purpose=purpose,
                    prompt=prompt,
                    name=str(name) if name else None,
                )
                if background
                else self.worker_registry.spawn(
                    agent=agent,
                    purpose=purpose,
                    prompt=prompt,
                    name=str(name) if name else None,
                )
            )
            verb = "started" if background else "completed"
            return ToolResult(
                "task",
                "OK",
                f"Agent {agent} {verb} as {record.id}",
                {
                    "agent": agent,
                    "worker_id": record.id,
                    "task_id": record.id,
                    "name": record.name,
                    "status": record.status,
                    "output": record.latest_output,
                    "send_message_hint": f"Use SendMessage with to='{record.id}' to continue this worker.",
                    "task_output_hint": f"Use TaskOutput with task_id='{record.id}' to poll this worker.",
                },
            )
        output = self.task_runner(agent, purpose, prompt) if self.task_runner is not None else ""
        return ToolResult("task", "OK", f"Agent {agent} completed", {"agent": agent, "output": output})

    def _task_create(self, parameters: dict[str, Any]) -> ToolResult:
        subject = str(parameters.get("subject") or parameters.get("title") or parameters.get("name") or parameters.get("purpose") or "").strip()
        description = str(parameters.get("description") or parameters.get("prompt") or parameters.get("content") or "").strip()
        if not subject:
            raise ToolExecutionError("TaskCreate requires `subject`")
        task = create_list_task(
            self.session.dir,
            subject=subject,
            description=description,
            active_form=str(parameters.get("activeForm") or parameters.get("active_form") or ""),
            owner=str(parameters.get("owner") or ""),
            metadata=parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {},
        )
        return ToolResult(
            "task_create",
            "OK",
            f"Created task #{task['id']}: {task['subject']}",
            {"task": {"id": task["id"], "subject": task["subject"]}},
        )

    def _task_get(self, parameters: dict[str, Any]) -> ToolResult:
        task_id = _list_task_id(parameters)
        if not task_id:
            raise ToolExecutionError("TaskGet requires `taskId`")
        task = get_list_task(self.session.dir, task_id)
        if task is None:
            return ToolResult("task_get", "OK", "Task not found", {"task": None})
        return ToolResult("task_get", "OK", f"Loaded task #{task_id}", {"task": task})

    def _task_list(self, parameters: dict[str, Any]) -> ToolResult:
        tasks = list_list_tasks(self.session.dir)
        resolved = {str(task.get("id")) for task in tasks if task.get("status") == "completed"}
        rows = []
        status_filter = str(parameters.get("status") or "").strip()
        for task in tasks:
            if status_filter and task.get("status") != status_filter:
                continue
            blocked_by = [item for item in task.get("blockedBy", []) if item not in resolved] if isinstance(task.get("blockedBy"), list) else []
            rows.append(
                {
                    "id": task.get("id"),
                    "subject": task.get("subject", ""),
                    "status": task.get("status", "pending"),
                    "owner": task.get("owner", ""),
                    "blockedBy": blocked_by,
                }
            )
        return ToolResult("task_list", "OK", f"Listed {len(rows)} task(s)", {"tasks": rows})

    def _task_update(self, parameters: dict[str, Any]) -> ToolResult:
        task_id = _list_task_id(parameters)
        if not task_id:
            raise ToolExecutionError("TaskUpdate requires `taskId`")
        result = update_list_task(
            self.session.dir,
            task_id=task_id,
            subject=str(parameters["subject"]) if "subject" in parameters else None,
            description=str(parameters["description"]) if "description" in parameters else None,
            active_form=str(parameters.get("activeForm") or parameters.get("active_form")) if ("activeForm" in parameters or "active_form" in parameters) else None,
            status=str(parameters["status"]) if "status" in parameters else None,
            owner=str(parameters["owner"]) if "owner" in parameters else None,
            add_blocks=[str(item) for item in parameters.get("addBlocks", parameters.get("add_blocks", []))] if isinstance(parameters.get("addBlocks", parameters.get("add_blocks", [])), list) else None,
            add_blocked_by=[str(item) for item in parameters.get("addBlockedBy", parameters.get("add_blocked_by", []))] if isinstance(parameters.get("addBlockedBy", parameters.get("add_blocked_by", [])), list) else None,
            metadata=parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else None,
        )
        status = "OK" if result.get("success") else "BLOCKED"
        return ToolResult("task_update", status, str(result.get("error") or f"Updated task #{task_id}"), result)

    def _task_output(self, parameters: dict[str, Any]) -> ToolResult:
        if self.worker_registry is None:
            raise ToolExecutionError("worker registry is not configured")
        key = _task_key(parameters)
        block = _bool_parameter(parameters.get("block", parameters.get("wait", True)), default=True)
        timeout_ms = int(parameters.get("timeout", 30000))
        deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
        if block:
            while time.monotonic() < deadline:
                record = self.worker_registry.get(key)
                if record.status not in {"running", "pending"}:
                    break
                time.sleep(0.1)
        output = self.worker_registry.output(
            key,
            full=bool(parameters.get("full", False)),
            max_chars=int(parameters.get("max_chars", 20000)),
        )
        worker = output.get("worker") if isinstance(output, dict) else {}
        worker_status = str(worker.get("status") if isinstance(worker, dict) else "")
        retrieval_status = "success" if worker_status not in {"running", "pending"} else ("timeout" if block else "not_ready")
        return ToolResult("task_output", "OK", f"Loaded output for {key}", {"retrieval_status": retrieval_status, **output})

    def _send_message(self, parameters: dict[str, Any]) -> ToolResult:
        if self.worker_registry is None:
            raise ToolExecutionError("worker registry is not configured")
        to = str(parameters.get("to") or parameters.get("worker_id") or parameters.get("task_id") or "")
        if not to:
            raise ToolExecutionError("SendMessage requires `to`")
        prompt = str(parameters.get("message") or parameters.get("prompt") or parameters.get("content") or "")
        record = self.worker_registry.send(to=to, prompt=prompt)
        return ToolResult(
            "send_message",
            "OK",
            f"Continued worker {record.id}",
            {"worker_id": record.id, "agent": record.agent, "status": record.status, "output": record.latest_output},
        )

    def _task_stop(self, parameters: dict[str, Any]) -> ToolResult:
        if self.worker_registry is None:
            raise ToolExecutionError("worker registry is not configured")
        to = str(parameters.get("to") or parameters.get("worker_id") or parameters.get("task_id") or "")
        if not to:
            raise ToolExecutionError("TaskStop requires `to` or `task_id`")
        reason = str(parameters.get("reason") or "")
        record = self.worker_registry.stop(to=to, reason=reason)
        return ToolResult("task_stop", "OK", f"Stopped worker {record.id}", {"worker_id": record.id, "status": record.status, "reason": reason})

    def _ask_user_question(self, parameters: dict[str, Any]) -> ToolResult:
        question = str(parameters["question"])
        options = parameters.get("options") or []
        if not isinstance(options, list):
            options = []
        if not self.assume_yes:
            question_node = self.session.start_node(
                "question",
                "user-input",
                status="waiting_user",
                metadata={"question": question, "options": options},
            )
            pending = record_pending_question(
                self.session,
                question=question,
                options=options,
                default=str(parameters.get("default")) if parameters.get("default") is not None else None,
            )
            self.session.update_node(question_node, evidence={"pending_question": str(self.session.path("pending-question.json"))})
            return ToolResult(
                "ask_user_question",
                "BLOCKED",
                "User input required",
                {
                    "question": question,
                    "options": options,
                    "pending_question": pending,
                    "resume_hint": f"answer {self.session.id} <your answer>",
                },
            )
        answer = str(options[0]) if options else str(parameters.get("default", "yes"))
        return ToolResult(
            "ask_user_question",
            "OK",
            f"Assume-yes selected: {answer}",
            {"question": question, "answer": answer, "options": options},
        )

    def _todo_write(self, parameters: dict[str, Any]) -> ToolResult:
        items = parameters.get("items", parameters.get("todos", []))
        if not isinstance(items, list):
            raise ToolExecutionError("todo_write requires items or todos list")
        normalized = []
        for index, item in enumerate(items, start=1):
            if isinstance(item, dict):
                normalized.append(item)
            else:
                normalized.append({"id": str(index), "content": str(item), "status": "pending"})
        self.session.write_json("todos/latest.json", {"items": normalized})
        return ToolResult("todo_write", "OK", f"Recorded {len(normalized)} todos", {"items": normalized})

    def _skill(self, parameters: dict[str, Any]) -> ToolResult:
        name = str(parameters.get("name", parameters.get("skill", ""))).strip()
        if not name:
            raise ToolExecutionError("skill action requires name")
        loader = SkillRepositoryLoader(self.project_root, additional_dirs=self.additional_dirs)
        document = loader.load_skill_by_reference(name)
        if not model_invocable(document) and not bool(parameters.get("user_invoked") or parameters.get("allow_disabled")):
            return ToolResult(
                "skill",
                "BLOCKED",
                f"Skill {name} is not model-invocable",
                {"name": name, "path": str(document.path), "metadata": document.metadata},
            )
        skill_arguments = str(
            parameters.get(
                "arguments",
                parameters.get("args", parameters.get("input", parameters.get("prompt", self.invocation_arguments))),
            )
        )
        rendered_body = render_markdown_body(document=document, arguments=skill_arguments, project_root=self.project_root)
        support_files = [
            str(path.relative_to(document.path.parent))
            for path in loader.skill_support_files(document, limit=80)
        ]
        loaded_name = str(document.metadata.get("name") or document.path.parent.name)
        self.session.record_invoked_skill(
            name=loaded_name,
            path=document.path,
            content=rendered_body,
            agent=self.agent_name,
            metadata=document.metadata,
        )
        if str(document.metadata.get("context", "")).strip() == "fork":
            if self.task_runner is None:
                raise ToolExecutionError(f"forked skill {name} requires a task runner")
            agent = str(document.metadata.get("agent") or "general-purpose")
            output = self.task_runner(
                agent,
                f"Forked skill {document.metadata.get('name') or document.path.parent.name}",
                (
                    "Execute this Claude skill in an isolated forked context and return the final result.\n\n"
                    f"Source: {document.path}\n\n"
                    f"Original invocation arguments: {skill_arguments}\n\n"
                    f"Frontmatter: {json.dumps(document.metadata, ensure_ascii=False)}\n\n"
                    f"Skill body:\n{rendered_body}\n\n"
                    f"Supporting files:\n{support_files}"
                ),
            )
            return ToolResult(
                "skill",
                "OK",
                f"Forked skill {document.metadata.get('name') or document.path.parent.name} completed",
                {
                    "name": document.metadata.get("name") or document.path.parent.name,
                    "path": str(document.path),
                    "metadata": document.metadata,
                    "context": "fork",
                    "arguments": skill_arguments,
                    "output": output,
                    "support_files": support_files,
                },
            )
        return ToolResult(
            "skill",
            "OK",
            f"Loaded skill {document.metadata.get('name') or document.path.parent.name}",
            {
                "name": document.metadata.get("name") or document.path.parent.name,
                "path": str(document.path),
                "metadata": document.metadata,
                "body": document.body,
                "rendered_body": rendered_body,
                "arguments": skill_arguments,
                "support_files": support_files,
                "instruction": (
                    "The requested skill has now been loaded into this runtime turn. "
                    "Follow its rendered_body directly. If it needs another skill, request another `skill` action."
                ),
            },
        )

    def _discover_skills(self, parameters: dict[str, Any]) -> ToolResult:
        query = str(parameters.get("query") or "").strip().lower()
        model_only = bool(parameters.get("model_only", True))
        touched = parameters.get("touched_paths")
        touched_paths = [str(item) for item in touched] if isinstance(touched, list) else []
        loader = SkillRepositoryLoader(self.project_root, additional_dirs=self.additional_dirs)
        listings = loader.skill_listings(touched_paths=touched_paths, model_only=model_only)
        rows = [item.__dict__ | {"path": str(item.path)} for item in listings]
        if query:
            rows = [
                row for row in rows
                if query in str(row.get("name", "")).lower() or query in str(row.get("description", "")).lower()
            ]
        limit = int(parameters.get("limit", 80))
        return ToolResult("discover_skills", "OK", f"Discovered {len(rows[:limit])} skill(s)", {"skills": rows[:limit], "total": len(rows)})

    def _tool_search(self, parameters: dict[str, Any]) -> ToolResult:
        query = str(parameters.get("query") or parameters.get("q") or "")
        limit = int(parameters.get("limit", 8))
        results = search_runtime_tools(self.project_root, query=query, limit=limit, additional_dirs=self.additional_dirs)
        return ToolResult("tool_search", "OK", f"Found {len(results)} tool/search result(s)", {"query": query, "results": results})

    def _plan_mode(self, parameters: dict[str, Any]) -> ToolResult:
        operation = _operation(parameters)
        if operation in {"enter", "enter_plan_mode", "plan"}:
            state = enter_plan_mode(
                self.session,
                plan=str(parameters.get("plan") or parameters.get("content") or ""),
                reason=str(parameters.get("reason") or ""),
            )
            self.session.event("plan.enter", "Entered runtime plan mode", state=state)
            return ToolResult("plan_mode", "OK", "Entered plan mode", state)
        if operation in {"exit", "exit_plan_mode", "approve"}:
            state = exit_plan_mode(
                self.session,
                approved=bool(parameters.get("approved", True)),
                reason=str(parameters.get("reason") or ""),
            )
            self.session.event("plan.exit", "Exited runtime plan mode", state=state)
            return ToolResult("plan_mode", "OK", "Exited plan mode", state)
        if operation in {"verify", "verify_plan_execution"}:
            evidence = parameters.get("evidence")
            if not isinstance(evidence, dict):
                evidence = {key: value for key, value in parameters.items() if key not in {"operation", "action"}}
            state = verify_plan_execution(self.session, evidence=evidence)
            status = "OK" if state.get("verified") else "BLOCKED"
            self.session.event("plan.verify", "Verified runtime plan execution", state=state)
            return ToolResult("plan_mode", status, "Plan verification passed" if status == "OK" else "Plan verification incomplete", state)
        raise ToolExecutionError(f"unknown plan_mode operation: {operation}")

    def _config(self, parameters: dict[str, Any]) -> ToolResult:
        operation = _operation(parameters)
        loader = SkillRepositoryLoader(self.project_root, additional_dirs=self.additional_dirs)
        if operation in {"load", "get", "inspect"}:
            return ToolResult(
                "config",
                "OK",
                "Loaded runtime configuration summary",
                {
                    "project_root": str(self.project_root),
                    "additional_dirs": [str(path) for path in self.additional_dirs],
                    "plugin_root": str(self.plugin_root) if self.plugin_root else "",
                    "settings": [str(path) for path in loader.settings_candidates()],
                    "plugins": loader.plugin_statuses(),
                    "preapproved_tools": sorted(self.preapproved_tools),
                    "agent_name": self.agent_name,
                    "agent_memory_scope": self.agent_memory_scope or "",
                },
            )
        if operation in {"plugin_enable", "plugin_disable"}:
            from .plugins import set_plugin_enabled

            name = _required(parameters, "name")
            root = parameters.get("root") or parameters.get("plugin_root")
            state = set_plugin_enabled(self.project_root, name=name, root=str(root) if root else None, enabled=operation == "plugin_enable")
            return ToolResult("config", "OK", f"Plugin {name} {'enabled' if operation == 'plugin_enable' else 'disabled'}", {"state": state})
        raise ToolExecutionError(f"unknown config operation: {operation}")

    def _notebook_edit(self, parameters: dict[str, Any]) -> ToolResult:
        path = self._resolve_write_path(str(parameters.get("notebook_path") or parameters.get("path") or ""))
        result = edit_notebook(
            path,
            cell_number=int(parameters.get("cell_number", parameters.get("index", 0))),
            source=str(parameters.get("source") or parameters.get("content") or ""),
            cell_type=str(parameters.get("cell_type") or "code"),
            edit_mode=str(parameters.get("edit_mode") or parameters.get("mode") or "replace"),
        )
        self.session.add_artifact(path, metadata={"tool": "notebook_edit", **result})
        return ToolResult("notebook_edit", "OK", f"Edited notebook {path}", result)

    def _snip(self, parameters: dict[str, Any]) -> ToolResult:
        path = self._resolve_read_path(str(parameters.get("path") or parameters.get("file_path") or ""))
        result = snip_file(
            path,
            start_line=int(parameters.get("start_line", parameters.get("line", 1))),
            end_line=_optional_int(parameters.get("end_line")),
            max_lines=int(parameters.get("max_lines", 200)),
        )
        return ToolResult("snip", "OK", f"Snipped {path}", result)

    def _send_user_file(self, parameters: dict[str, Any]) -> ToolResult:
        path = self._resolve_read_path(str(parameters.get("path") or parameters.get("file_path") or ""))
        result = register_user_file(
            self.session.dir,
            path,
            copy=bool(parameters.get("copy", False)),
            max_chars=int(parameters.get("max_chars", 12000)),
        )
        self.session.add_artifact(result["path"], metadata={"tool": "send_user_file", "source": result["source"]})
        return ToolResult("send_user_file", "OK", f"Registered user file {path}", result)

    def _review_artifact(self, parameters: dict[str, Any]) -> ToolResult:
        record = {
            "artifact": str(parameters.get("artifact") or parameters.get("path") or ""),
            "verdict": str(parameters.get("verdict") or parameters.get("status") or ""),
            "notes": str(parameters.get("notes") or parameters.get("review") or ""),
            "metadata": parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {},
        }
        path = append_session_record(self.session.dir, "artifact-reviews.jsonl", record)
        return ToolResult("review_artifact", "OK", "Recorded artifact review", {"path": str(path), "review": record})

    def _brief(self, parameters: dict[str, Any]) -> ToolResult:
        record = {
            "title": str(parameters.get("title") or parameters.get("name") or "brief"),
            "content": str(parameters.get("content") or parameters.get("text") or parameters.get("summary") or ""),
            "metadata": parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {},
        }
        path = append_session_record(self.session.dir, "briefs.jsonl", record)
        self.session.event(
            "assistant.brief",
            record["content"],
            title=record["title"],
            path=str(path),
            metadata=record["metadata"],
        )
        return ToolResult("brief", "OK", f"Recorded brief {record['title']}", {"path": str(path), "brief": record})

    def _remote_trigger(self, parameters: dict[str, Any]) -> ToolResult:
        record = {
            "target": str(parameters.get("target") or parameters.get("name") or ""),
            "event": str(parameters.get("event") or parameters.get("operation") or parameters.get("action") or "trigger"),
            "payload": parameters.get("payload") if isinstance(parameters.get("payload"), dict) else {},
            "metadata": parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {},
        }
        path = append_session_record(self.session.dir, "remote-triggers.jsonl", record)
        return ToolResult("remote_trigger", "OK", "Recorded remote trigger request", {"path": str(path), "trigger": record})

    def _structured_output(self, parameters: dict[str, Any]) -> ToolResult:
        record = {
            "schema": parameters.get("schema") if isinstance(parameters.get("schema"), dict) else {},
            "value": parameters.get("value", parameters.get("output", parameters.get("content", ""))),
            "metadata": parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {},
        }
        path = append_session_record(self.session.dir, "structured-output.jsonl", record)
        return ToolResult("structured_output", "OK", "Recorded structured output", {"path": str(path), "output": record})

    def _workflow(self, parameters: dict[str, Any]) -> ToolResult:
        operation = _operation(parameters)
        key = str(parameters.get("id") or parameters.get("name") or "default")
        if operation in {"load", "list", "get"}:
            return ToolResult("workflow", "OK", "Loaded workflow state", load_named_state(self.session.dir, "workflows.json"))
        if operation in {"delete", "remove"}:
            deleted = delete_named_state(self.session.dir, "workflows.json", key=key)
            return ToolResult("workflow", "OK", f"Deleted workflow {key}", {"deleted": deleted})
        value = {
            "status": str(parameters.get("status") or operation or "updated"),
            "steps": parameters.get("steps") if isinstance(parameters.get("steps"), list) else [],
            "summary": str(parameters.get("summary") or parameters.get("content") or ""),
            "metadata": parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {},
        }
        item = upsert_named_state(self.session.dir, "workflows.json", key=key, value=value)
        return ToolResult("workflow", "OK", f"Updated workflow {key}", {"id": key, "workflow": item})

    def _team_create(self, parameters: dict[str, Any]) -> ToolResult:
        name = str(parameters.get("name") or parameters.get("team") or "default")
        members = parameters.get("members")
        item = upsert_named_state(
            self.session.dir,
            "teams.json",
            key=name,
            value={
                "members": [str(member) for member in members] if isinstance(members, list) else [],
                "purpose": str(parameters.get("purpose") or ""),
                "metadata": parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {},
            },
        )
        return ToolResult("team_create", "OK", f"Created team {name}", {"name": name, "team": item})

    def _team_delete(self, parameters: dict[str, Any]) -> ToolResult:
        name = str(parameters.get("name") or parameters.get("team") or "default")
        deleted = delete_named_state(self.session.dir, "teams.json", key=name)
        return ToolResult("team_delete", "OK", f"Deleted team {name}", {"name": name, "deleted": deleted})

    def _enter_worktree(self, parameters: dict[str, Any]) -> ToolResult:
        result = create_worktree(
            self.project_root,
            self.session.dir,
            name=str(parameters.get("name") or ""),
            branch=str(parameters.get("branch") or ""),
            base=str(parameters.get("base") or parameters.get("from") or ""),
        )
        return ToolResult("enter_worktree", "OK", f"Created worktree {result['path']}", result)

    def _exit_worktree(self, parameters: dict[str, Any]) -> ToolResult:
        result = exit_worktree(
            self.project_root,
            self.session.dir,
            path=str(parameters.get("path") or parameters.get("worktree") or self.project_root),
            remove=bool(parameters.get("remove", False)),
        )
        return ToolResult("exit_worktree", "OK", "Updated worktree state", result)

    def _cron_create(self, parameters: dict[str, Any]) -> ToolResult:
        job = create_cron(
            self.session.dir,
            name=str(parameters.get("name") or "runtime-cron"),
            schedule=str(parameters.get("schedule") or parameters.get("cron") or ""),
            command=str(parameters.get("command") or parameters.get("prompt") or ""),
            metadata=parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {},
            recurring=bool(parameters.get("recurring", True)),
            durable=bool(parameters.get("durable", False)),
        )
        start_cron_timer(self.session.dir, job)
        return ToolResult("cron_create", "OK", f"Created cron {job['id']}", {"job": job})

    def _cron_list(self, parameters: dict[str, Any]) -> ToolResult:
        jobs = list_cron(self.session.dir)
        return ToolResult("cron_list", "OK", f"Listed {len(jobs)} cron job(s)", {"jobs": jobs})

    def _cron_delete(self, parameters: dict[str, Any]) -> ToolResult:
        job_id = str(parameters.get("id") or parameters.get("job_id") or "").strip()
        if not job_id:
            raise ToolExecutionError("cron_delete requires `id` or `job_id`")
        deleted = delete_cron(self.session.dir, job_id=job_id)
        return ToolResult("cron_delete", "OK", f"Deleted cron {job_id}", {"deleted": deleted})

    def _monitor(self, parameters: dict[str, Any]) -> ToolResult:
        operation = _operation(parameters)
        data: dict[str, Any] = {
            "session": _load_json_file(self.session.dir / "session-state.json"),
            "task_tree": _load_json_file(self.session.dir / "task-tree.json"),
            "workers": _load_json_file(self.session.dir / "workers.json"),
            "tasks": _load_json_file(self.session.dir / "tasks.json"),
            "cron": _load_json_file(self.session.dir / "cron.json"),
            "cron_fires": _load_jsonl_file(self.session.dir / "cron-fires.jsonl"),
            "jobs": _load_json_file(self.session.dir / "job-state" / "jobs" / "jobs.json"),
        }
        if operation in {"load", "state", "list"}:
            return ToolResult("monitor", "OK", "Loaded runtime monitor state", data)
        return ToolResult("monitor", "OK", f"Monitor operation {operation}", data)

    def _lsp(self, parameters: dict[str, Any]) -> ToolResult:
        raw_command = parameters.get("command")
        if isinstance(raw_command, list):
            command = [str(item) for item in raw_command]
        else:
            command = shlex.split(str(raw_command or ""))
        result = run_lsp_command(command, project_root=self.project_root, timeout=int(parameters.get("timeout", 30)))
        self.session.event("lsp.command", "LSP command executed", command=command, status=result.get("status"))
        return ToolResult("lsp", str(result.get("status") or "OK"), "LSP command executed", {"command": command, "result": result})

    def _project_memory_read(self, parameters: dict[str, Any]) -> ToolResult:
        section = str(parameters.get("section") or "all")
        content = read_project_memory(self.project_root, section=section)
        return ToolResult(
            "project_memory_read",
            "OK",
            f"Read runtime project memory section {section}",
            {"section": section, "content": content},
        )

    def _project_memory_write(self, parameters: dict[str, Any]) -> ToolResult:
        section = str(parameters.get("section") or parameters.get("name") or "notes")
        content = str(parameters.get("content") or parameters.get("text") or "")
        append = bool(parameters.get("append", True))
        path = write_project_memory(self.project_root, section=section, content=content, append=append)
        return ToolResult(
            "project_memory_write",
            "OK",
            f"Wrote runtime project memory section {section}",
            {"section": section, "path": str(path), "append": append},
        )

    def _asset_register(self, parameters: dict[str, Any]) -> ToolResult:
        asset = parameters.get("asset", parameters)
        if not isinstance(asset, dict):
            raise ToolExecutionError("asset_register requires an object")
        path = record_asset(self.project_root, asset)
        asset_path = asset.get("path") or asset.get("file") or asset.get("asset_path")
        if asset_path:
            self.session.add_artifact(str(asset_path), metadata={"tool": "asset_register", "manifest": str(path), "asset": asset})
        return ToolResult(
            "asset_register",
            "OK",
            "Registered asset in runtime project memory",
            {"path": str(path), "asset": asset},
        )

    def _capability_list(self, parameters: dict[str, Any]) -> ToolResult:
        capabilities = [item.to_dict() for item in discover_capabilities(self.project_root, additional_dirs=self.additional_dirs)]
        namespace = str(parameters.get("namespace") or "").strip()
        if namespace:
            capabilities = [item for item in capabilities if str(item.get("namespace") or "") == namespace]
        return ToolResult(
            "capability_list",
            "OK",
            f"Listed {len(capabilities)} runtime capabilities",
            {"capabilities": capabilities},
        )

    def _web_fetch(self, parameters: dict[str, Any]) -> ToolResult:
        url = str(parameters["url"])
        with urllib.request.urlopen(url, timeout=int(parameters.get("timeout", 20))) as response:
            content_type = response.headers.get("content-type", "")
            data = response.read(int(parameters.get("max_bytes", 200000)))
        text = data.decode("utf-8", errors="replace")
        return ToolResult(
            "web_fetch",
            "OK",
            f"Fetched {url}",
            {"url": url, "content_type": content_type, "content": text[:100000]},
        )

    def _web_search(self, parameters: dict[str, Any]) -> ToolResult:
        query = str(parameters["query"])
        encoded = urllib.parse.urlencode({"q": query})
        url = f"https://duckduckgo.com/html/?{encoded}"
        with urllib.request.urlopen(
            urllib.request.Request(url, headers={"User-Agent": "codex-skill-runtime/1.0"}),
            timeout=int(parameters.get("timeout", 20)),
        ) as response:
            data = response.read(int(parameters.get("max_bytes", 200000)))
        text = data.decode("utf-8", errors="replace")
        return ToolResult("web_search", "OK", f"Searched web for {query}", {"query": query, "html": text[:100000]})

    def _web_browser(self, parameters: dict[str, Any]) -> ToolResult:
        browser = LightweightBrowser(self.session.dir)
        operation = _operation(parameters)
        if operation in {"open", "fetch", "navigate", "load"}:
            url = str(parameters.get("url") or "")
            if not url:
                raise ToolExecutionError("web_browser open requires `url`")
            page = browser.open(url, timeout=int(parameters.get("timeout", 20)), max_bytes=int(parameters.get("max_bytes", 500000)))
            return ToolResult(
                "web_browser",
                "OK",
                f"Opened {page.url}",
                {"url": page.url, "title": page.title, "content_type": page.content_type, "text": page.text[:100000], "links": page.links[:100]},
            )
        if operation == "click":
            index = _optional_int(parameters.get("index"))
            page = browser.click(index, text=str(parameters.get("text") or ""), href=str(parameters.get("href") or ""), timeout=int(parameters.get("timeout", 20)))
            return ToolResult("web_browser", "OK", f"Clicked to {page.url}", {"url": page.url, "title": page.title, "text": page.text[:100000], "links": page.links[:100]})
        if operation == "find":
            matches = browser.find(str(parameters.get("pattern") or parameters.get("text") or ""))
            return ToolResult("web_browser", "OK", f"Found {len(matches)} browser match(es)", {"matches": matches})
        if operation in {"current", "state"}:
            page = browser.current()
            return ToolResult("web_browser", "OK", f"Current browser page {page.url}", {"url": page.url, "title": page.title, "text": page.text[:100000], "links": page.links[:100]})
        raise ToolExecutionError(f"unknown web_browser operation: {operation}")

    def _mcp(self, parameters: dict[str, Any]) -> ToolResult:
        tool = str(parameters.get("tool", ""))
        arguments = parameters.get("arguments", {})
        if not isinstance(arguments, dict):
            raise ToolExecutionError("mcp arguments must be an object")
        try:
            result = call_mcp_tool(
                project_root=self.project_root,
                tool=tool,
                arguments=arguments,
                timeout=int(parameters.get("timeout", 45)),
                extra_servers=self.agent_mcp_servers,
                additional_dirs=self.additional_dirs,
            )
        except MCPBridgeError as exc:
            return ToolResult("mcp", "BLOCKED", str(exc), {"tool": tool, "arguments": arguments})
        failure = _mcp_failure(result)
        if failure is not None:
            status, message = failure
            return ToolResult(
                "mcp",
                status,
                message,
                result,
            )
        return ToolResult("mcp", "OK", f"Called MCP tool {tool}", result)

    def _mcp_auth(self, parameters: dict[str, Any]) -> ToolResult:
        server = str(parameters.get("server") or parameters.get("server_name") or parameters.get("name") or "")
        raw_tool = str(parameters.get("tool") or "")
        if not server and raw_tool.startswith("mcp__"):
            server = raw_tool.removeprefix("mcp__").split("__", 1)[0]
        if not server:
            raise ToolExecutionError("mcp_auth requires `server` or `tool`")
        try:
            result = authenticate_mcp_server(
                project_root=self.project_root,
                server_name=server,
                callback_url=str(parameters.get("callback_url") or "") or None,
                code=str(parameters.get("code") or "") or None,
                extra_servers=self.agent_mcp_servers,
                additional_dirs=self.additional_dirs,
            )
        except Exception as exc:
            return ToolResult("mcp_auth", "BLOCKED", str(exc), {"server": server})
        status = str(result.get("status") or result.get("result", {}).get("status") or "")
        tool_status = "OK" if status in {"authenticated", "auth_url"} else "BLOCKED"
        message = str(result.get("message") or result.get("result", {}).get("message") or f"MCP auth {status or 'completed'} for {server}")
        return ToolResult("mcp_auth", tool_status, message, result)

    def _list_mcp_resources(self, parameters: dict[str, Any]) -> ToolResult:
        server = str(parameters.get("server") or parameters.get("server_name") or "")
        cursor = str(parameters.get("cursor") or "")
        try:
            result = list_mcp_resources(
                project_root=self.project_root,
                server_name=server,
                cursor=cursor,
                timeout=int(parameters.get("timeout", 45)),
                extra_servers=self.agent_mcp_servers,
                additional_dirs=self.additional_dirs,
            )
        except MCPBridgeError as exc:
            return ToolResult("list_mcp_resources", "BLOCKED", str(exc), {"server": server})
        if isinstance(result.get("results"), list) and not result.get("results") and result.get("errors"):
            return ToolResult("list_mcp_resources", "BLOCKED", "No configured MCP server returned resources", result)
        return ToolResult("list_mcp_resources", "OK", "Listed MCP resources", result)

    def _read_mcp_resource(self, parameters: dict[str, Any]) -> ToolResult:
        uri = str(parameters.get("uri") or parameters.get("url") or "")
        if not uri:
            raise ToolExecutionError("read_mcp_resource requires `uri`")
        server = str(parameters.get("server") or parameters.get("server_name") or "")
        try:
            result = read_mcp_resource(
                project_root=self.project_root,
                uri=uri,
                server_name=server,
                timeout=int(parameters.get("timeout", 45)),
                extra_servers=self.agent_mcp_servers,
                additional_dirs=self.additional_dirs,
            )
        except MCPBridgeError as exc:
            return ToolResult("read_mcp_resource", "BLOCKED", str(exc), {"server": server, "uri": uri})
        return ToolResult("read_mcp_resource", "OK", f"Read MCP resource {uri}", result)

    def _mcp_elicitation(self, parameters: dict[str, Any]) -> ToolResult:
        operation = _operation(parameters)
        path = self.session.path("mcp-elicitation.json")
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace")) if path.exists() else {"requests": []}
        except (OSError, ValueError):
            data = {"requests": []}
        requests = data.get("requests")
        if not isinstance(requests, list):
            requests = []
        if operation in {"request", "ask", "create"}:
            request = {
                "id": str(parameters.get("id") or f"elicitation-{len(requests) + 1:03d}"),
                "server": str(parameters.get("server") or ""),
                "message": str(parameters.get("message") or parameters.get("question") or ""),
                "schema": parameters.get("schema") if isinstance(parameters.get("schema"), dict) else {},
                "status": "waiting",
                "created_at": self.session.id,
            }
            requests.append(request)
            path.write_text(json.dumps({"requests": requests}, ensure_ascii=False, indent=2), encoding="utf-8")
            return ToolResult("mcp_elicitation", "BLOCKED", "MCP elicitation requires a response", {"request": request, "path": str(path)})
        if operation in {"respond", "answer", "complete"}:
            request_id = str(parameters.get("id") or parameters.get("request_id") or "")
            answer = parameters.get("answer", parameters.get("response", parameters.get("content", "")))
            for request in requests:
                if isinstance(request, dict) and (not request_id or request.get("id") == request_id):
                    request["status"] = "answered"
                    request["answer"] = answer
                    request["answered_at"] = self.session.id
                    path.write_text(json.dumps({"requests": requests}, ensure_ascii=False, indent=2), encoding="utf-8")
                    return ToolResult("mcp_elicitation", "OK", f"Answered MCP elicitation {request.get('id')}", {"request": request, "path": str(path)})
            raise ToolExecutionError(f"MCP elicitation request not found: {request_id}")
        if operation in {"list", "load"}:
            return ToolResult("mcp_elicitation", "OK", f"Loaded {len(requests)} MCP elicitation request(s)", {"requests": requests, "path": str(path)})
        raise ToolExecutionError(f"unknown mcp_elicitation operation: {operation}")

    def _memory_read(self, parameters: dict[str, Any]) -> ToolResult:
        agent = str(parameters.get("agent") or self.agent_name)
        scope = str(parameters.get("scope") or self.agent_memory_scope or "local")
        text = agent_memory_context(self.project_root, agent_name=agent, scope=scope)
        return ToolResult("memory_read", "OK", f"Read {scope} memory for {agent}", {"agent": agent, "scope": scope, "content": text})

    def _memory_write(self, parameters: dict[str, Any]) -> ToolResult:
        agent = str(parameters.get("agent") or self.agent_name)
        scope = str(parameters.get("scope") or self.agent_memory_scope or "local")
        content = str(parameters.get("content") or parameters.get("text") or "")
        append = bool(parameters.get("append", True))
        path = write_agent_memory(self.project_root, agent_name=agent, scope=scope, content=content, append=append)
        return ToolResult("memory_write", "OK", f"Wrote {scope} memory for {agent}", {"agent": agent, "scope": scope, "path": str(path)})

    def _bridge(self, parameters: dict[str, Any]) -> ToolResult:
        operation = _operation(parameters)
        bridge = LocalBridge(self.project_root)
        if operation in {"register", "register_environment"}:
            metadata = parameters.get("metadata")
            environment = bridge.register_environment(
                bridge_id=str(parameters.get("bridge_id") or "") or None,
                metadata=metadata if isinstance(metadata, dict) else {},
            )
            self.session.event(
                "bridge.register",
                f"Registered bridge environment {environment.environment_id}",
                environment_id=environment.environment_id,
                bridge_id=environment.bridge_id,
            )
            return ToolResult(
                "bridge",
                "OK",
                f"Registered bridge environment {environment.environment_id}",
                {
                    "environment_id": environment.environment_id,
                    "bridge_id": environment.bridge_id,
                    "root": str(environment.root),
                },
            )
        if operation in {"enqueue", "enqueue_work"}:
            environment_id = _required(parameters, "environment_id")
            data = parameters.get("data")
            work_id = bridge.enqueue_work(
                environment_id,
                kind=str(parameters.get("kind") or parameters.get("type") or "message"),
                data=data if isinstance(data, dict) else {"value": data},
            )
            self.session.event("bridge.enqueue", f"Queued bridge work {work_id}", environment_id=environment_id, work_id=work_id)
            return ToolResult("bridge", "OK", f"Queued bridge work {work_id}", {"environment_id": environment_id, "work_id": work_id})
        if operation in {"poll", "poll_work"}:
            environment_id = _required(parameters, "environment_id")
            work = bridge.poll_work(environment_id)
            summary = "No queued bridge work" if work is None else f"Delivered bridge work {work.get('id')}"
            return ToolResult("bridge", "OK", summary, {"environment_id": environment_id, "work": work})
        if operation in {"ack", "ack_work"}:
            environment_id = _required(parameters, "environment_id")
            work_id = str(parameters.get("work_id") or parameters.get("id") or "")
            if not work_id:
                raise ToolExecutionError("bridge ack requires `work_id`")
            state = str(parameters.get("state") or "acknowledged")
            bridge.ack_work(environment_id, work_id, state=state)
            self.session.event("bridge.ack", f"Bridge work {work_id} marked {state}", environment_id=environment_id, work_id=work_id, state=state)
            return ToolResult("bridge", "OK", f"Bridge work {work_id} marked {state}", {"environment_id": environment_id, "work_id": work_id, "state": state})
        if operation == "heartbeat":
            environment_id = _required(parameters, "environment_id")
            work_id = str(parameters.get("work_id") or parameters.get("id") or "")
            if not work_id:
                raise ToolExecutionError("bridge heartbeat requires `work_id`")
            bridge.heartbeat(environment_id, work_id)
            self.session.event("bridge.heartbeat", f"Bridge heartbeat for {work_id}", environment_id=environment_id, work_id=work_id)
            return ToolResult("bridge", "OK", f"Heartbeat recorded for {work_id}", {"environment_id": environment_id, "work_id": work_id})
        if operation in {"session_event", "write_session_event"}:
            session_id = str(parameters.get("session_id") or self.session.id)
            event = parameters.get("event")
            if not isinstance(event, dict):
                event = {
                    "type": str(parameters.get("type") or "bridge.event"),
                    "message": str(parameters.get("message") or ""),
                    "data": parameters.get("data") if isinstance(parameters.get("data"), dict) else {},
                }
            path = bridge.write_session_event(session_id, event)
            self.session.event("bridge.session_event", f"Bridge session event written for {session_id}", bridge_session_id=session_id, path=str(path))
            return ToolResult("bridge", "OK", f"Wrote bridge session event for {session_id}", {"session_id": session_id, "path": str(path)})
        if operation in {"archive", "archive_session"}:
            session_id = str(parameters.get("session_id") or self.session.id)
            bridge.archive_session(session_id)
            self.session.event("bridge.archive", f"Archived bridge session {session_id}", bridge_session_id=session_id)
            return ToolResult("bridge", "OK", f"Archived bridge session {session_id}", {"session_id": session_id})
        if operation in {"reconnect", "reconnect_session"}:
            environment_id = _required(parameters, "environment_id")
            session_id = str(parameters.get("session_id") or self.session.id)
            pointer = bridge.reconnect_session(environment_id, session_id)
            self.session.event("bridge.reconnect", f"Bridge reconnect pointer updated for {session_id}", environment_id=environment_id, bridge_session_id=session_id)
            return ToolResult("bridge", "OK", f"Bridge reconnect pointer updated for {session_id}", {"environment_id": environment_id, "session_id": session_id, "path": str(pointer)})
        raise ToolExecutionError(f"unknown bridge operation: {operation}")

    def _voice(self, parameters: dict[str, Any]) -> ToolResult:
        operation = _operation(parameters)
        voice = VoiceRuntime(self.project_root)
        if operation == "start":
            session = voice.start()
            self.session.event("voice.start", f"Started voice session {session.session_id}", voice_session_id=session.session_id)
            return ToolResult("voice", "OK", f"Started voice session {session.session_id}", _voice_session_data(session))
        if operation in {"append", "append_transcript"}:
            session_id = _required(parameters, "session_id")
            text = str(parameters.get("text") or parameters.get("content") or "")
            session = voice.append_transcript(session_id, text)
            self.session.event("voice.append", f"Appended voice transcript for {session_id}", voice_session_id=session_id, chars=len(text))
            return ToolResult("voice", "OK", f"Appended transcript for {session_id}", _voice_session_data(session))
        if operation == "finalize":
            session_id = _required(parameters, "session_id")
            session = voice.finalize(session_id)
            text = session_text(session)
            self.session.event("voice.finalize", f"Finalized voice session {session_id}", voice_session_id=session_id, chars=len(text))
            return ToolResult("voice", "OK", f"Finalized voice session {session_id}", {**_voice_session_data(session), "transcript": text})
        if operation == "load":
            session_id = _required(parameters, "session_id")
            session = voice.load(session_id)
            return ToolResult("voice", "OK", f"Loaded voice session {session_id}", {**_voice_session_data(session), "transcript": session_text(session)})
        if operation in {"latest", "context"}:
            context = voice_context(self.project_root)
            return ToolResult("voice", "OK", "Loaded latest voice transcript context", {"context": context})
        raise ToolExecutionError(f"unknown voice operation: {operation}")

    def _ide(self, parameters: dict[str, Any]) -> ToolResult:
        operation = _operation(parameters)
        if operation == "selection":
            file_path = str(parameters.get("file_path") or parameters.get("path") or "")
            if not file_path:
                raise ToolExecutionError("ide selection requires `file_path` or `path`")
            selection = IDESelection(
                file_path=file_path,
                text=str(parameters.get("text") or ""),
                start_line=_optional_int(parameters.get("start_line")),
                end_line=_optional_int(parameters.get("end_line")),
            )
            path = write_ide_selection(self.project_root, selection)
            self.session.event("ide.selection", f"IDE selection updated for {file_path}", path=str(path), file_path=file_path)
            return ToolResult("ide", "OK", f"IDE selection updated for {file_path}", {"path": str(path), "selection": asdict(selection)})
        if operation == "diagnostics":
            diagnostics = parameters.get("diagnostics")
            if not isinstance(diagnostics, list):
                diagnostics = []
            path = write_ide_diagnostics(self.project_root, [item for item in diagnostics if isinstance(item, dict)])
            self.session.event("ide.diagnostics", "IDE diagnostics updated", path=str(path), count=len(diagnostics))
            return ToolResult("ide", "OK", f"IDE diagnostics updated ({len(diagnostics)})", {"path": str(path), "diagnostics": diagnostics})
        if operation in {"lsp_command", "lsp"}:
            raw_command = parameters.get("command")
            if isinstance(raw_command, list):
                command = [str(item) for item in raw_command]
            else:
                command = shlex.split(str(raw_command or ""))
            result = run_lsp_command(command, project_root=self.project_root, timeout=int(parameters.get("timeout", 30)))
            self.session.event("ide.lsp_command", "IDE/LSP command executed", command=command, status=result.get("status"))
            return ToolResult("ide", str(result.get("status") or "OK"), "IDE/LSP command executed", {"command": command, "result": result})
        if operation in {"load", "context"}:
            context = ide_context(self.project_root)
            return ToolResult("ide", "OK", "Loaded IDE context", {"context": context})
        raise ToolExecutionError(f"unknown ide operation: {operation}")

    def _resolve_read_path(self, value: str) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = self.project_root / path
        path = path.resolve()
        if not path.exists():
            raise ToolExecutionError(f"path does not exist: {path}")
        return path

    def _resolve_write_path(self, value: str) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = self.project_root / path
        path = path.resolve()
        try:
            rel = path.relative_to(self.project_root)
        except ValueError as exc:
            raise ToolExecutionError(f"write path outside project root: {path}") from exc
        if rel.parts and rel.parts[0] == ".claude":
            raise ToolExecutionError(f"writes to .claude are blocked: {path}")
        return path

    def _permission_decision(self, tool: str, parameters: dict[str, Any]):
        if self.preapproved_tools and not _allowed_by_frontmatter(tool, parameters, self.preapproved_tools):
            claude_tool = _CLAUDE_TOOL_NAMES.get(tool, tool)
            if self.assume_yes:
                return PermissionDecision("ALLOW", f"assume-yes approved tool outside allowed-tools: {claude_tool}", None)
            return PermissionDecision("ASK", f"tool not preapproved by allowed-tools: {claude_tool}", None)
        return self.hooks.permission_decision(
            _CLAUDE_TOOL_NAMES.get(tool, tool),
            _claude_permission_parameters(tool, parameters),
            assume_yes=self.assume_yes,
        )

    def _fire_pre_tool_hooks(self, tool: str, parameters: dict[str, Any]):
        tool_name = _CLAUDE_TOOL_NAMES.get(tool, tool)
        return self.hooks.fire(
            "PreToolUse",
            matcher_value=tool_name,
            payload={
                "tool": tool_name,
                "tool_name": tool_name,
                "tool_input": _claude_tool_input(tool, parameters),
            },
            session=self.session,
        )

    def _fire_post_tool_hooks(self, tool: str, parameters: dict[str, Any], result: ToolResult):
        tool_name = _CLAUDE_TOOL_NAMES.get(tool, tool)
        return self.hooks.fire(
            "PostToolUse",
            matcher_value=tool_name,
            payload={
                "tool": tool_name,
                "tool_name": tool_name,
                "tool_input": _claude_tool_input(tool, parameters),
                "tool_result": result.summary,
                "tool_response": asdict(result),
            },
            session=self.session,
        )

    def _fire_post_tool_failure_hooks(self, tool: str, parameters: dict[str, Any], result: ToolResult):
        tool_name = _CLAUDE_TOOL_NAMES.get(tool, tool)
        return self.hooks.fire(
            "PostToolUseFailure",
            matcher_value=tool_name,
            payload={
                "tool": tool_name,
                "tool_name": tool_name,
                "tool_input": _claude_tool_input(tool, parameters),
                "error": result.summary,
                "tool_response": asdict(result),
            },
            session=self.session,
        )

    def _next_tool_id(self) -> str:
        self.session.path("tools")
        with self._lock:
            self._counter += 1
            return f"{self._counter:03d}"

_TOOL_ALIASES = {
    "read": "read_file",
    "readfile": "read_file",
    "read_file": "read_file",
    "Read": "read_file",
    "glob": "glob",
    "Glob": "glob",
    "grep": "grep",
    "Grep": "grep",
    "write": "write_file",
    "writefile": "write_file",
    "write_file": "write_file",
    "Write": "write_file",
    "edit": "edit_file",
    "editfile": "edit_file",
    "edit_file": "edit_file",
    "Edit": "edit_file",
    "multiedit": "multi_edit",
    "multi_edit": "multi_edit",
    "MultiEdit": "multi_edit",
    "bash": "bash",
    "Bash": "bash",
    "powershell": "powershell",
    "PowerShell": "powershell",
    "terminalcapture": "terminal_capture",
    "terminal_capture": "terminal_capture",
    "TerminalCapture": "terminal_capture",
    "repl": "repl",
    "REPL": "repl",
    "sleep": "sleep",
    "Sleep": "sleep",
    "task": "task",
    "Task": "task",
    "agent": "agent",
    "Agent": "agent",
    "taskcreate": "task_create",
    "task_create": "task_create",
    "TaskCreate": "task_create",
    "taskget": "task_get",
    "task_get": "task_get",
    "TaskGet": "task_get",
    "tasklist": "task_list",
    "task_list": "task_list",
    "TaskList": "task_list",
    "taskoutput": "task_output",
    "task_output": "task_output",
    "TaskOutput": "task_output",
    "taskupdate": "task_update",
    "task_update": "task_update",
    "TaskUpdate": "task_update",
    "askuserquestion": "ask_user_question",
    "ask_user_question": "ask_user_question",
    "AskUserQuestion": "ask_user_question",
    "todowrite": "todo_write",
    "todo_write": "todo_write",
    "TodoWrite": "todo_write",
    "skill": "skill",
    "Skill": "skill",
    "discoverskills": "discover_skills",
    "discover_skills": "discover_skills",
    "DiscoverSkills": "discover_skills",
    "toolsearch": "tool_search",
    "tool_search": "tool_search",
    "ToolSearch": "tool_search",
    "enterplanmode": "plan_mode",
    "enter_plan_mode": "plan_mode",
    "EnterPlanMode": "plan_mode",
    "exitplanmode": "plan_mode",
    "exit_plan_mode": "plan_mode",
    "ExitPlanMode": "plan_mode",
    "verifyplanexecution": "plan_mode",
    "verify_plan_execution": "plan_mode",
    "VerifyPlanExecution": "plan_mode",
    "verifyplanexecutiontool": "plan_mode",
    "planmode": "plan_mode",
    "plan_mode": "plan_mode",
    "PlanMode": "plan_mode",
    "config": "config",
    "Config": "config",
    "project_memory_read": "project_memory_read",
    "ProjectMemoryRead": "project_memory_read",
    "project_memory_write": "project_memory_write",
    "ProjectMemoryWrite": "project_memory_write",
    "asset_register": "asset_register",
    "AssetRegister": "asset_register",
    "capability_list": "capability_list",
    "CapabilityList": "capability_list",
    "capabilities": "capability_list",
    "notebookedit": "notebook_edit",
    "notebook_edit": "notebook_edit",
    "NotebookEdit": "notebook_edit",
    "snip": "snip",
    "Snip": "snip",
    "senduserfile": "send_user_file",
    "send_user_file": "send_user_file",
    "SendUserFile": "send_user_file",
    "reviewartifact": "review_artifact",
    "review_artifact": "review_artifact",
    "ReviewArtifact": "review_artifact",
    "brief": "brief",
    "Brief": "brief",
    "sendusermessage": "brief",
    "SendUserMessage": "brief",
    "remote_trigger": "remote_trigger",
    "remotetrigger": "remote_trigger",
    "RemoteTrigger": "remote_trigger",
    "structured_output": "structured_output",
    "structuredoutput": "structured_output",
    "StructuredOutput": "structured_output",
    "workflow": "workflow",
    "Workflow": "workflow",
    "teamcreate": "team_create",
    "team_create": "team_create",
    "TeamCreate": "team_create",
    "teamdelete": "team_delete",
    "team_delete": "team_delete",
    "TeamDelete": "team_delete",
    "enterworktree": "enter_worktree",
    "enter_worktree": "enter_worktree",
    "EnterWorktree": "enter_worktree",
    "exitworktree": "exit_worktree",
    "exit_worktree": "exit_worktree",
    "ExitWorktree": "exit_worktree",
    "croncreate": "cron_create",
    "cron_create": "cron_create",
    "CronCreate": "cron_create",
    "cronlist": "cron_list",
    "cron_list": "cron_list",
    "CronList": "cron_list",
    "crondelete": "cron_delete",
    "cron_delete": "cron_delete",
    "CronDelete": "cron_delete",
    "monitor": "monitor",
    "Monitor": "monitor",
    "lsp": "lsp",
    "LSP": "lsp",
    "webfetch": "web_fetch",
    "web_fetch": "web_fetch",
    "WebFetch": "web_fetch",
    "websearch": "web_search",
    "web_search": "web_search",
    "WebSearch": "web_search",
    "webbrowser": "web_browser",
    "web_browser": "web_browser",
    "WebBrowser": "web_browser",
    "mcp": "mcp",
    "MCP": "mcp",
    "mcpauth": "mcp_auth",
    "mcp_auth": "mcp_auth",
    "mcpauthenticate": "mcp_auth",
    "mcp_authenticate": "mcp_auth",
    "McpAuth": "mcp_auth",
    "McpAuthTool": "mcp_auth",
    "listmcpresources": "list_mcp_resources",
    "list_mcp_resources": "list_mcp_resources",
    "ListMcpResources": "list_mcp_resources",
    "ListMcpResourcesTool": "list_mcp_resources",
    "readmcpresource": "read_mcp_resource",
    "read_mcp_resource": "read_mcp_resource",
    "ReadMcpResource": "read_mcp_resource",
    "ReadMcpResourceTool": "read_mcp_resource",
    "mcpelicitation": "mcp_elicitation",
    "mcp_elicitation": "mcp_elicitation",
    "McpElicitation": "mcp_elicitation",
    "sendmessage": "send_message",
    "send_message": "send_message",
    "SendMessage": "send_message",
    "taskstop": "task_stop",
    "task_stop": "task_stop",
    "TaskStop": "task_stop",
    "memory_read": "memory_read",
    "MemoryRead": "memory_read",
    "memory_write": "memory_write",
    "MemoryWrite": "memory_write",
    "bridge": "bridge",
    "Bridge": "bridge",
    "voice": "voice",
    "Voice": "voice",
    "ide": "ide",
    "IDE": "ide",
}

_CLAUDE_TOOL_NAMES = {
    "read_file": "Read",
    "glob": "Glob",
    "grep": "Grep",
    "write_file": "Write",
    "edit_file": "Edit",
    "multi_edit": "MultiEdit",
    "bash": "Bash",
    "powershell": "PowerShell",
    "terminal_capture": "TerminalCapture",
    "repl": "REPL",
    "sleep": "Sleep",
    "task": "Task",
    "agent": "Agent",
    "task_create": "TaskCreate",
    "task_get": "TaskGet",
    "task_list": "TaskList",
    "task_output": "TaskOutput",
    "task_update": "TaskUpdate",
    "ask_user_question": "AskUserQuestion",
    "todo_write": "TodoWrite",
    "skill": "Skill",
    "discover_skills": "DiscoverSkills",
    "tool_search": "ToolSearch",
    "plan_mode": "PlanMode",
    "config": "Config",
    "project_memory_read": "Read",
    "project_memory_write": "Write",
    "asset_register": "Write",
    "capability_list": "Read",
    "notebook_edit": "NotebookEdit",
    "snip": "Snip",
    "send_user_file": "SendUserFile",
    "review_artifact": "ReviewArtifact",
    "brief": "Brief",
    "remote_trigger": "RemoteTrigger",
    "structured_output": "StructuredOutput",
    "workflow": "Workflow",
    "team_create": "TeamCreate",
    "team_delete": "TeamDelete",
    "enter_worktree": "EnterWorktree",
    "exit_worktree": "ExitWorktree",
    "cron_create": "CronCreate",
    "cron_list": "CronList",
    "cron_delete": "CronDelete",
    "monitor": "Monitor",
    "lsp": "LSP",
    "web_fetch": "WebFetch",
    "web_search": "WebSearch",
    "web_browser": "WebBrowser",
    "mcp": "mcp",
    "mcp_auth": "McpAuth",
    "list_mcp_resources": "ListMcpResources",
    "read_mcp_resource": "ReadMcpResource",
    "mcp_elicitation": "McpElicitation",
    "send_message": "SendMessage",
    "task_stop": "TaskStop",
    "memory_read": "Read",
    "memory_write": "Write",
    "bridge": "Bridge",
    "voice": "Voice",
    "ide": "IDE",
}


def _normalize_tool_name(value: str) -> str:
    compact = value.strip()
    if compact.startswith("mcp__"):
        return "mcp"
    return _TOOL_ALIASES.get(compact, _TOOL_ALIASES.get(compact.replace("-", "_"), compact))


def _parse_allowed_tools(value: Any, *, plugin_root: Path | None = None) -> set[str]:
    if value is None or value == "":
        return set()
    raw_tokens: list[str] = []
    if isinstance(value, list):
        for item in value:
            raw_tokens.extend(_split_allowed_tool_string(_expand_plugin_root(str(item), plugin_root)))
    else:
        raw_tokens.extend(_split_allowed_tool_string(_expand_plugin_root(str(value), plugin_root)))
    return {token.strip() for token in raw_tokens if token.strip()}


def _split_allowed_tool_string(value: str) -> list[str]:
    if "," in value:
        return [part.strip() for part in value.split(",")]
    return [part.strip() for part in value.split()]


def _allowed_by_frontmatter(tool: str, parameters: dict[str, Any], allowed: set[str]) -> bool:
    claude_tool = _CLAUDE_TOOL_NAMES.get(tool, tool)
    candidates = {
        tool,
        claude_tool,
        claude_tool.lower(),
        tool.replace("_", "-"),
    }
    if tool.startswith("task_"):
        candidates.update({"Task", "task"})
    if tool in {"mcp_auth", "list_mcp_resources", "read_mcp_resource", "mcp_elicitation"}:
        candidates.update({"mcp", "MCP"})
    if tool in {"snip", "send_user_file", "discover_skills", "monitor", "config", "cron_list"}:
        candidates.update({"Read", "read"})
    if tool in {"notebook_edit", "review_artifact", "brief", "remote_trigger", "structured_output", "workflow", "team_create", "team_delete", "cron_create", "cron_delete"}:
        candidates.update({"Write", "write", "Edit", "edit"})
    if tool in {"enter_worktree", "exit_worktree", "sleep", "lsp"}:
        candidates.update({"Bash", "bash"})
    mcp_tool = str(parameters.get("tool") or "")
    if tool == "mcp" and mcp_tool:
        candidates.add(mcp_tool)
    if tool == "mcp_auth":
        server = str(parameters.get("server") or parameters.get("server_name") or parameters.get("name") or "")
        if server:
            candidates.add(f"mcp__{server}__authenticate")
    command = str(parameters.get("command") or "")
    for raw in allowed:
        token = raw.strip()
        if not token:
            continue
        if token in candidates:
            return True
        if token.endswith("*") and any(fnmatch.fnmatch(candidate, token) for candidate in candidates):
            return True
        if token.startswith("Bash(") and token.endswith(")") and tool == "bash":
            pattern = token.removeprefix("Bash(").removesuffix(")")
            if fnmatch.fnmatch(command, pattern):
                return True
        if token.startswith("mcp__") and tool == "mcp" and mcp_tool and fnmatch.fnmatch(mcp_tool, token):
            return True
    return False


def _expand_plugin_root(value: str, plugin_root: Path | None) -> str:
    if plugin_root is None:
        return value
    return value.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin_root)).replace("$CLAUDE_PLUGIN_ROOT", str(plugin_root))


def _claude_permission_parameters(tool: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if tool == "read_file":
        return {"path": str(parameters.get("path", ""))}
    if tool == "write_file":
        return {"path": str(parameters.get("path", ""))}
    if tool in {"edit_file", "multi_edit"}:
        return {"path": str(parameters.get("path", ""))}
    if tool == "notebook_edit":
        return {"path": str(parameters.get("notebook_path") or parameters.get("path") or "")}
    if tool in {"snip", "send_user_file"}:
        return {"path": str(parameters.get("path") or parameters.get("file_path") or "")}
    if tool == "bash":
        return {"command": str(parameters.get("command", ""))}
    if tool in {"powershell", "terminal_capture", "repl", "lsp"}:
        return {"command": str(parameters.get("command") or parameters.get("code") or "")}
    if tool == "web_fetch":
        return {"url": str(parameters.get("url", ""))}
    if tool == "mcp":
        return {"tool": str(parameters.get("tool", ""))}
    if tool in {"mcp_auth", "list_mcp_resources", "read_mcp_resource", "mcp_elicitation"}:
        return {"server": str(parameters.get("server") or ""), "uri": str(parameters.get("uri") or "")}
    if tool in {"bridge", "voice", "ide", "plan_mode", "web_browser", "config", "workflow", "monitor"}:
        return {"operation": str(parameters.get("operation") or parameters.get("action") or "")}
    return parameters


def _claude_tool_input(tool: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if tool == "read_file":
        return {"file_path": str(parameters.get("path", ""))}
    if tool == "write_file":
        return {"file_path": str(parameters.get("path", "")), "content": str(parameters.get("content", ""))}
    if tool == "edit_file":
        return {
            "file_path": str(parameters.get("path", "")),
            "old_string": str(parameters.get("old", "")),
            "new_string": str(parameters.get("new", "")),
        }
    if tool == "multi_edit":
        return {"file_path": str(parameters.get("path", "")), "edits": parameters.get("edits", [])}
    if tool == "bash":
        return {"command": str(parameters.get("command", ""))}
    if tool == "powershell":
        return {"command": str(parameters.get("command", ""))}
    if tool == "terminal_capture":
        return {"command": parameters.get("command", ""), "shell": str(parameters.get("shell") or "")}
    if tool == "repl":
        return {"language": str(parameters.get("language") or "python"), "code": str(parameters.get("code") or "")}
    if tool == "notebook_edit":
        return {
            "notebook_path": str(parameters.get("notebook_path") or parameters.get("path") or ""),
            "cell_number": parameters.get("cell_number", parameters.get("index", "")),
            "edit_mode": str(parameters.get("edit_mode") or parameters.get("mode") or "replace"),
        }
    if tool in {"snip", "send_user_file"}:
        return {"path": str(parameters.get("path") or parameters.get("file_path") or "")}
    if tool == "web_fetch":
        return {"url": str(parameters.get("url", ""))}
    if tool == "web_search":
        return {"query": str(parameters.get("query", ""))}
    if tool == "web_browser":
        return dict(parameters)
    if tool == "mcp":
        return {"tool": str(parameters.get("tool", "")), "arguments": parameters.get("arguments", {})}
    if tool in {"list_mcp_resources", "read_mcp_resource", "mcp_elicitation"}:
        return dict(parameters)
    return dict(parameters)


def _apply_hook_updated_input(tool: str, parameters: dict[str, Any], updated: dict[str, Any]) -> dict[str, Any]:
    mapped = dict(parameters)
    key_map = {
        "file_path": "path",
        "old_string": "old",
        "new_string": "new",
    }
    for key, value in updated.items():
        if key == "tool_input" and isinstance(value, dict):
            mapped = _apply_hook_updated_input(tool, mapped, value)
            continue
        mapped[key_map.get(key, key)] = value
    return mapped


def _operation(parameters: dict[str, Any]) -> str:
    return str(parameters.get("operation") or parameters.get("action") or "load").strip().lower().replace("-", "_")


def _required(parameters: dict[str, Any], key: str) -> str:
    value = str(parameters.get(key) or "").strip()
    if not value:
        raise ToolExecutionError(f"missing required parameter `{key}`")
    return value


def _task_key(parameters: dict[str, Any]) -> str:
    value = str(parameters.get("to") or parameters.get("worker_id") or parameters.get("task_id") or parameters.get("id") or "").strip()
    if not value:
        raise ToolExecutionError("task operation requires `to`, `worker_id`, `task_id`, or `id`")
    return value


def _list_task_id(parameters: dict[str, Any]) -> str:
    return str(parameters.get("taskId") or parameters.get("task_id") or parameters.get("id") or "").strip()


def _plan_operation_from_raw_tool(raw_tool: str) -> str:
    lowered = raw_tool.strip().lower().replace("-", "_")
    if lowered in {"enterplanmode", "enter_plan_mode"}:
        return "enter"
    if lowered in {"exitplanmode", "exit_plan_mode"}:
        return "exit"
    if lowered in {"verifyplanexecution", "verify_plan_execution"}:
        return "verify"
    return ""


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _bool_parameter(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    lowered = str(value).strip().lower()
    if lowered in {"1", "true", "yes", "y", "on"}:
        return True
    if lowered in {"0", "false", "no", "n", "off"}:
        return False
    return default


def _voice_session_data(session: Any) -> dict[str, Any]:
    return {
        "session_id": session.session_id,
        "state": session.state,
        "chunks": session.chunks,
        "started_at": session.started_at,
        "finalized_at": session.finalized_at,
    }


def _load_json_file(path: Path) -> Any:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}


def _load_jsonl_file(path: Path) -> list[Any]:
    if not path.exists():
        return []
    rows = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for line in lines:
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _normalize_action_parameters(tool: str, parameters: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(parameters)
    if tool == "edit_file":
        for target, aliases in {
            "old": ("old_string", "old_text"),
            "new": ("new_string", "new_text"),
        }.items():
            if target not in normalized:
                for alias in aliases:
                    if alias in normalized:
                        normalized[target] = normalized[alias]
                        break
    nested = normalized.get("arguments")
    if not isinstance(nested, dict):
        return normalized
    if tool == "mcp":
        if "tool" not in normalized and nested.get("tool"):
            normalized["tool"] = nested["tool"]
            inner = nested.get("arguments")
            if isinstance(inner, dict):
                normalized["arguments"] = inner
            else:
                normalized["arguments"] = {
                    key: value for key, value in nested.items() if key not in {"tool", "timeout"}
                }
            if "timeout" in nested and "timeout" not in normalized:
                normalized["timeout"] = nested["timeout"]
        return normalized
    if tool == "plan_mode":
        for alias, operation in {
            "enter_plan_mode": "enter",
            "EnterPlanMode": "enter",
            "exit_plan_mode": "exit",
            "ExitPlanMode": "exit",
            "verify_plan_execution": "verify",
            "VerifyPlanExecution": "verify",
        }.items():
            if normalized.get("tool") == alias:
                normalized["operation"] = operation
    outer_keys = {key for key in normalized if key not in {"arguments", "timeout"}}
    if not outer_keys:
        return {**nested, **{key: value for key, value in normalized.items() if key != "arguments"}}
    return normalized


def _display_read_path(path: Path, project_root: Path) -> str:
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(project_root))
    except ValueError:
        return str(resolved)


def _write_text_lf(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _status_for_tool_result(result: ToolResult) -> str:
    if result.status == "OK":
        return "done"
    if result.status == "BLOCKED":
        return "blocked"
    return "failed"


def _compact_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    compacted: dict[str, Any] = {}
    for key, value in parameters.items():
        if isinstance(value, str):
            compacted[key] = value[:500]
        elif isinstance(value, (int, float, bool)) or value is None:
            compacted[key] = value
        elif isinstance(value, list):
            compacted[key] = value[:20]
        elif isinstance(value, dict):
            compacted[key] = {str(k): str(v)[:200] for k, v in list(value.items())[:20]}
        else:
            compacted[key] = str(value)[:500]
    return compacted


def _mcp_failure(result: dict[str, Any]) -> tuple[str, str] | None:
    response = result.get("result")
    if not isinstance(response, dict):
        return None
    if isinstance(response.get("error"), dict):
        error = response["error"]
        return ("ERROR", str(error.get("message") or "MCP JSON-RPC request failed"))
    payload = response.get("result", response)
    if not isinstance(payload, dict):
        return None
    if payload.get("isError") is True:
        return ("ERROR", "MCP tool returned an error result")
    business_status = str(payload.get("status") or "").lower()
    structured = payload.get("structuredContent")
    if not business_status and isinstance(structured, dict):
        business_status = str(structured.get("status") or "").lower()
    if business_status in {"unsupported", "blocked"}:
        message = _mcp_failure_message(payload, structured, business_status)
        return ("BLOCKED", message)
    if business_status in {"error", "failed", "fail"}:
        message = _mcp_failure_message(payload, structured, business_status)
        return ("ERROR", message)
    return None


def _mcp_failure_message(payload: dict[str, Any], structured: Any, default: str) -> str:
    if isinstance(structured, dict) and structured.get("message"):
        return str(structured["message"])
    if payload.get("message"):
        return str(payload["message"])
    return default
