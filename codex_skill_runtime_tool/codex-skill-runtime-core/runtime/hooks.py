from __future__ import annotations

import json
import hashlib
import os
import re
import shlex
import subprocess
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .session import RuntimeSession
from .state_paths import runtime_state_path
from .services.async_hooks import AsyncHookService


@dataclass
class HookResult:
    event: str
    matcher: str
    command: str
    returncode: int
    stdout: str
    stderr: str
    skipped: bool = False
    output: dict[str, Any] | None = None
    decision: str | None = None
    system_message: str = ""
    permission_decision: str | None = None
    updated_input: dict[str, Any] | None = None


@dataclass(frozen=True)
class HookSource:
    path: Path
    settings: dict[str, Any]
    plugin_root: Path | None
    script_root: Path


@dataclass(frozen=True)
class PermissionDecision:
    status: str
    reason: str
    rule: str | None = None


PromptHookRunner = Callable[
    [str, dict[str, Any], Optional[RuntimeSession], Optional[Path], int],
    subprocess.CompletedProcess[str],
]

AgentHookRunner = Callable[
    [str, str, dict[str, Any], Optional[RuntimeSession], Optional[Path], int],
    subprocess.CompletedProcess[str],
]

_AGENT_HOOK_UNSUPPORTED_EVENTS = frozenset({"SessionStart", "Setup", "SubagentStart"})


class HookDispatcher:
    def __init__(
        self,
        settings_path: Path | Iterable[Path],
        project_root: Path,
        *,
        prompt_runner: PromptHookRunner | None = None,
        agent_runner: AgentHookRunner | None = None,
        inline_sources: Iterable[tuple[Path, dict[str, Any], Path | None]] | None = None,
        async_service: AsyncHookService | None = None,
        async_launcher: Callable[[str], None] | None = None,
    ) -> None:
        paths = [settings_path] if isinstance(settings_path, Path) else list(settings_path)
        self.settings_path = paths[0] if paths else project_root / ".claude" / "settings.json"
        self.settings_paths = paths
        self.project_root = project_root
        self.prompt_runner = prompt_runner
        self.agent_runner = agent_runner
        self.inline_sources = list(inline_sources or [])
        self.async_service = async_service
        self.async_launcher = async_launcher
        self._agent_hook_state = threading.local()
        self.sources = self._load_sources()
        self.settings = self._merged_settings()

    def _load_sources(self) -> list[HookSource]:
        sources: list[HookSource] = []
        for path in self.settings_paths:
            if not path.exists():
                continue
            settings = json.loads(path.read_text(encoding="utf-8"))
            plugin_root = _plugin_root_for_settings(path)
            sources.append(HookSource(path=path, settings=settings, plugin_root=plugin_root, script_root=_hook_script_root(path, plugin_root, self.project_root)))
        if not sources and self.settings_path.exists():
            settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
            plugin_root = _plugin_root_for_settings(self.settings_path)
            sources.append(HookSource(path=self.settings_path, settings=settings, plugin_root=plugin_root, script_root=_hook_script_root(self.settings_path, plugin_root, self.project_root)))
        for path, settings, plugin_root in self.inline_sources:
            sources.append(HookSource(path=path, settings=settings, plugin_root=plugin_root, script_root=_hook_script_root(path, plugin_root, self.project_root)))
        return sources

    def _merged_settings(self) -> dict[str, Any]:
        merged: dict[str, Any] = {"hooks": {}, "permissions": {"allow": [], "ask": [], "deny": []}}
        for source in self.sources:
            for event, entries in source.settings.get("hooks", {}).items():
                merged["hooks"].setdefault(event, []).extend(entries)
            for key in ["allow", "ask", "deny"]:
                merged["permissions"].setdefault(key, []).extend(source.settings.get("permissions", {}).get(key, []))
        return merged

    def fire(
        self,
        event: str,
        *,
        matcher_value: str = "",
        payload: dict[str, Any] | None = None,
        session: RuntimeSession | None = None,
        dry_run: bool = False,
    ) -> list[HookResult]:
        results: list[HookResult] = []
        seen: set[str] = set()
        hook_payload = self._build_payload(event, payload or {}, session=session)
        payload_text = json.dumps(hook_payload, ensure_ascii=False)

        for source in self.sources:
            hooks = source.settings.get("hooks", {}).get(event, [])
            for entry in hooks:
                matcher = entry.get("matcher", "")
                if not _matches(matcher, matcher_value):
                    continue
                for hook in entry.get("hooks", []):
                    identity = json.dumps(
                        {
                            "source": str(source.path.resolve()), "event": event,
                            "matcher": matcher, "handler": hook,
                        },
                        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                    )
                    if identity in seen:
                        continue
                    seen.add(identity)
                    hook_type = hook.get("type")
                    if hook.get("async") is True:
                        result = self._dispatch_async(
                            event=event, matcher=matcher, hook=hook, hook_type=hook_type,
                            hook_payload=hook_payload, payload_text=payload_text, source=source,
                            session=session, dry_run=dry_run,
                        )
                        results.append(result)
                        continue
                    if hook_type == "skill":
                        skill_name = str(hook.get("skill", ""))
                        if not skill_name:
                            results.append(_invalid_hook_result(
                                event, matcher, "skill", "required field missing: skill",
                            ))
                            continue
                        result = HookResult(
                            event=event,
                            matcher=matcher,
                            command=f"skill:{skill_name}",
                            returncode=0,
                            stdout=skill_name,
                            stderr="",
                        )
                        results.append(result)
                        if session is not None:
                            session.event(
                                "hook",
                                f"{event} hook skill: {skill_name}",
                                matcher=matcher,
                                returncode=0,
                                skipped=False,
                                stdout=skill_name,
                                stderr="",
                                source=str(source.path),
                            )
                        continue

                    if hook_type == "prompt":
                        prompt = _expand_plugin_root(str(hook.get("prompt", "")), source.plugin_root)
                        if event in _AGENT_HOOK_UNSUPPORTED_EVENTS:
                            results.append(_invalid_hook_result(
                                event, matcher, "prompt",
                                f"prompt hook is not supported for event {event}",
                            ))
                            continue
                        timeout = int(hook.get("timeout", 30))
                        if dry_run:
                            result = _make_hook_result(
                                event=event,
                                matcher=matcher,
                                command=f"prompt:{prompt[:120]}",
                                returncode=0,
                                stdout="",
                                stderr="",
                                skipped=True,
                            )
                        elif self.prompt_runner is None:
                            result = _make_hook_result(
                                event=event,
                                matcher=matcher,
                                command=f"prompt:{prompt[:120]}",
                                returncode=0,
                                stdout=json.dumps({"continue": True}, ensure_ascii=False),
                                stderr="prompt hook runner is not configured",
                                skipped=True,
                            )
                        else:
                            try:
                                completed = self.prompt_runner(
                                    prompt, hook_payload, session, source.plugin_root, timeout,
                                )
                            except (TimeoutError, subprocess.TimeoutExpired) as exc:
                                completed = subprocess.CompletedProcess(
                                    args=["prompt"], returncode=124, stdout="", stderr=str(exc),
                                )
                            except Exception as exc:
                                completed = subprocess.CompletedProcess(
                                    args=["prompt"], returncode=1, stdout="", stderr=str(exc),
                                )
                            result = _make_hook_result(
                                event=event,
                                matcher=matcher,
                                command=f"prompt:{prompt[:120]}",
                                returncode=completed.returncode,
                                stdout=completed.stdout,
                                stderr=completed.stderr,
                            )
                            if result.returncode != 0:
                                result = _fail_closed_handler_result(result)
                        results.append(result)
                        if session is not None:
                            session.event(
                                "hook",
                                f"{event} prompt hook",
                                matcher=matcher,
                                returncode=result.returncode,
                                skipped=result.skipped,
                                stdout=(result.stdout or "")[-2000:],
                                stderr=(result.stderr or "")[-2000:],
                                decision=result.decision,
                                permission_decision=result.permission_decision,
                                updated_input=result.updated_input,
                                source=str(source.path),
                            )
                        continue

                    if hook_type == "agent":
                        result = self._dispatch_agent(
                            event=event,
                            matcher=matcher,
                            hook=hook,
                            hook_payload=hook_payload,
                            source=source,
                            session=session,
                            dry_run=dry_run,
                        )
                        results.append(result)
                        if session is not None:
                            session.event(
                                "hook",
                                f"{event} agent hook",
                                matcher=matcher,
                                returncode=result.returncode,
                                skipped=result.skipped,
                                stdout=(result.stdout or "")[-2000:],
                                stderr=(result.stderr or "")[-2000:],
                                decision=result.decision,
                                permission_decision=result.permission_decision,
                                updated_input=result.updated_input,
                                source=str(source.path),
                            )
                        continue

                    if hook_type != "command":
                        results.append(_invalid_hook_result(
                            event, matcher, str(hook_type or "<missing>"),
                            f"unsupported hook handler type: {hook_type or '<missing>'}",
                        ))
                        continue
                    command = _expand_plugin_root(str(hook.get("command", "")), source.plugin_root)
                    if not command.strip():
                        results.append(_invalid_hook_result(
                            event, matcher, "command", "required field missing: command",
                        ))
                        continue
                    timeout = int(hook.get("timeout", 10))
                    if dry_run:
                        result = _make_hook_result(event=event, matcher=matcher, command=command, returncode=0, stdout="", stderr="", skipped=True)
                    else:
                        completed = self._run_command(
                            command=command,
                            payload_text=payload_text,
                            timeout=timeout,
                            session=session,
                            event=event,
                            plugin_root=source.plugin_root,
                            hook_script_root=source.script_root,
                        )
                        result = _make_hook_result(
                            event=event,
                            matcher=matcher,
                            command=command,
                            returncode=completed.returncode,
                            stdout=completed.stdout,
                            stderr=completed.stderr,
                        )
                    results.append(result)
                    if session is not None:
                        session.event(
                            "hook",
                            f"{event} hook: {command}",
                            matcher=matcher,
                            returncode=result.returncode,
                            skipped=result.skipped,
                            stdout=(result.stdout or "")[-2000:],
                            stderr=(result.stderr or "")[-2000:],
                            decision=result.decision,
                            permission_decision=result.permission_decision,
                            updated_input=result.updated_input,
                            source=str(source.path),
                        )
        return results

    def _dispatch_agent(
        self,
        *,
        event: str,
        matcher: str,
        hook: dict[str, Any],
        hook_payload: dict[str, Any],
        source: HookSource,
        session: RuntimeSession | None,
        dry_run: bool,
    ) -> HookResult:
        prompt = _expand_plugin_root(str(hook.get("prompt", "")), source.plugin_root)
        agent = str(hook.get("agent") or "hook-verifier")
        command = f"agent:{agent}:{prompt[:120]}"
        if not prompt.strip():
            return _invalid_hook_result(event, matcher, "agent", "required field missing: prompt")
        if event in _AGENT_HOOK_UNSUPPORTED_EVENTS:
            return _invalid_hook_result(
                event, matcher, "agent", f"agent hook is not supported for event {event}",
            )
        if getattr(self._agent_hook_state, "depth", 0) > 0:
            return _make_hook_result(
                event=event, matcher=matcher, command=command, returncode=0,
                stdout="", stderr="agent hook recursion suppressed", skipped=True,
            )
        if dry_run:
            return _make_hook_result(
                event=event, matcher=matcher, command=command, returncode=0,
                stdout="", stderr="", skipped=True,
            )
        if self.agent_runner is None:
            return _invalid_hook_result(
                event, matcher, "agent", "agent hook runner is not configured",
            )
        timeout = int(hook.get("timeout", 30))
        self._agent_hook_state.depth = 1
        try:
            try:
                completed = self.agent_runner(
                    agent, prompt, hook_payload, session, source.plugin_root, timeout,
                )
            except (TimeoutError, subprocess.TimeoutExpired) as exc:
                completed = subprocess.CompletedProcess(
                    args=["agent"], returncode=124, stdout="", stderr=str(exc),
                )
            except Exception as exc:
                completed = subprocess.CompletedProcess(
                    args=["agent"], returncode=1, stdout="", stderr=str(exc),
                )
        finally:
            self._agent_hook_state.depth = 0
        result = _make_hook_result(
            event=event,
            matcher=matcher,
            command=command,
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )
        if result.returncode != 0:
            return _fail_closed_handler_result(result)
        if result.output is None:
            return _invalid_hook_result(
                event, matcher, "agent", "agent hook must return a JSON object",
            )
        return result

    def _dispatch_async(
        self, *, event: str, matcher: str, hook: dict[str, Any], hook_type: str,
        hook_payload: dict[str, Any], payload_text: str, source: HookSource,
        session: RuntimeSession | None, dry_run: bool,
    ) -> HookResult:
        label = f"async:{hook_type or 'unknown'}"
        if dry_run:
            return HookResult(event, matcher, label, 0, "", "", skipped=True,
                              output={"async": True, "status": "DRY_RUN"})
        if hook_type != "command":
            message = f"unsupported async hook type: {hook_type or '<missing>'}"
            return HookResult(event, matcher, label, 1, "", message,
                              output={"async": True, "status": "UNSUPPORTED"})
        if self.async_service is None or self.async_launcher is None:
            message = "async hook service and launcher are required"
            return HookResult(event, matcher, label, 1, "", message,
                              output={"async": True, "status": "UNAVAILABLE"})

        command = _expand_plugin_root(str(hook.get("command", "")), source.plugin_root)
        timeout = int(hook.get("timeout", 10))
        env = {"CLAUDE_PROJECT_DIR": str(self.project_root)}
        if session is not None:
            env["CLAUDE_ENV_FILE"] = str(session.path("hook-env.json"))
        if source.plugin_root is not None:
            env["CLAUDE_PLUGIN_ROOT"] = str(source.plugin_root)
        request = {
            "handler_type": "command", "command": command, "cwd": str(self.project_root),
            "stdin": payload_text, "timeout": timeout, "env": env,
            "source": str(source.path), "plugin_root": str(source.plugin_root) if source.plugin_root else None,
            "event_payload": hook_payload,
        }
        identity = json.dumps(
            {"event": event, "matcher": matcher, "request": request},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        key = f"async-hook:{hashlib.sha256(identity).hexdigest()}"
        event_id = str(hook_payload.get("hook_event_id") or hook_payload.get("tool_use_id") or key)
        correlation_id = str(hook_payload.get("session_id") or event_id)
        run = self.async_service.dispatch_request(
            event, event_id=event_id, correlation_id=correlation_id,
            request=request, idempotency_key=key,
        )
        if self.async_service.reserve_launch(run.id):
            self.async_launcher(run.id)
        if session is not None:
            session.event(
                "hook.async.queued", f"{event} async hook queued", run_id=run.id,
                matcher=matcher, command=command, source=str(source.path),
            )
        return HookResult(
            event, matcher, f"async:{command}", 0, "", "", output={
                "async": True, "async_run_id": run.id, "status": run.status,
            },
        )

    def _build_payload(
        self,
        event: str,
        payload: dict[str, Any],
        *,
        session: RuntimeSession | None,
    ) -> dict[str, Any]:
        common: dict[str, Any] = {
            "session_id": session.id if session is not None else "",
            "transcript_path": str(session.events_path if session is not None else runtime_state_path(self.project_root, "transcript.jsonl")),
            "cwd": str(self.project_root),
            "permission_mode": "default",
            "hook_event_name": event,
            "hook_event_id": str(payload.get("hook_event_id") or uuid.uuid4().hex),
        }
        common.update(payload)
        if "tool" in common and "tool_name" not in common:
            common["tool_name"] = common["tool"]
        return common

    def is_denied_bash(self, command: str) -> bool:
        return self.permission_decision("Bash", {"command": command}, assume_yes=True).status == "DENY"

    def permission_decision(
        self,
        tool_name: str,
        parameters: dict[str, Any],
        *,
        assume_yes: bool = False,
    ) -> PermissionDecision:
        permissions = self.settings.get("permissions", {})
        for key, status in [("deny", "DENY"), ("ask", "ASK"), ("allow", "ALLOW")]:
            for rule in permissions.get(key, []):
                if not isinstance(rule, str):
                    continue
                expanded = _expand_plugin_root(rule, _plugin_root_for_rule_source(rule, self.sources))
                if _tool_rule_matches(expanded, tool_name, parameters):
                    if status == "ASK" and assume_yes:
                        return PermissionDecision("ALLOW", f"assume-yes approved ask rule: {expanded}", expanded)
                    return PermissionDecision(status, f"matched permission rule: {expanded}", expanded)
        return PermissionDecision("ALLOW", "no blocking permission rule matched", None)

    def _run_command(
        self,
        *,
        command: str,
        payload_text: str,
        timeout: int,
        session: RuntimeSession | None,
        event: str,
        plugin_root: Path | None = None,
        hook_script_root: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["CLAUDE_PROJECT_DIR"] = str(self.project_root)
        if session is not None:
            env["CLAUDE_ENV_FILE"] = str(session.path("hook-env.json"))
        if plugin_root is not None:
            env["CLAUDE_PLUGIN_ROOT"] = str(plugin_root)
        try:
            parts = shlex.split(command)
        except ValueError:
            parts = command.split()
        if len(parts) >= 2 and parts[0] == "bash" and parts[1].endswith(".sh") and session is not None:
            script_path = Path(parts[1]).expanduser()
            source = script_path.resolve() if script_path.is_absolute() else ((hook_script_root or self.project_root) / script_path).resolve()
            if source.exists() and source.is_file():
                normalized = source.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
                shim = session.path("hook-shims", f"{event}-{source.name}")
                _write_text_lf(shim, normalized)
                payload_path = session.path("hook-payloads", f"{event}-{source.name}.json")
                payload_path.write_text(payload_text + "\n", encoding="utf-8")
                args = ["bash", _bash_path(shim), *parts[2:]]
                try:
                    with payload_path.open("r", encoding="utf-8") as payload_handle:
                        return subprocess.run(
                            args,
                            cwd=str(self.project_root),
                            stdin=payload_handle,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            capture_output=True,
                            timeout=_bash_shim_timeout(timeout),
                            check=False,
                            env=env,
                        )
                except subprocess.TimeoutExpired as exc:
                    return _timeout_completed(args, exc)

        try:
            return subprocess.run(
                command,
                cwd=str(self.project_root),
                input=payload_text,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=True,
                capture_output=True,
                timeout=timeout,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            return _timeout_completed(command, exc)


def _bash_path(path: Path) -> str:
    text = str(path.resolve())
    if len(text) >= 3 and text[1:3] == ":\\":
        drive = text[0].lower()
        rest = text[3:].replace("\\", "/")
        return f"/mnt/{drive}/{rest}"
    return text.replace("\\", "/")


def _write_text_lf(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _bash_shim_timeout(timeout: int) -> int:
    if os.name != "nt":
        return timeout
    try:
        grace = int(os.environ.get("SKILL_RUNTIME_BASH_HOOK_TIMEOUT_GRACE_SECONDS", "10"))
    except ValueError:
        grace = 10
    return max(timeout, timeout + max(0, grace))


def _timeout_completed(args: Any, exc: subprocess.TimeoutExpired) -> subprocess.CompletedProcess[str]:
    stdout = _timeout_text(exc.stdout)
    stderr = _timeout_text(exc.stderr)
    timeout_message = f"Hook command timed out after {exc.timeout} seconds."
    stderr = f"{stderr}\n{timeout_message}".strip()
    return subprocess.CompletedProcess(args=args, returncode=124, stdout=stdout, stderr=stderr)


def _timeout_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def hook_block_reason(results: Iterable[HookResult], *, assume_yes: bool = False) -> str | None:
    candidates: list[tuple[int, int, str]] = []
    for index, result in enumerate(results):
        if result.skipped:
            continue
        message = result.system_message or result.stderr.strip() or result.stdout.strip()
        if result.returncode == 2:
            candidates.append((3, index, message or f"{result.event} hook blocked by exit code 2: {result.command}"))
        if result.decision in {"block", "blocked", "deny", "denied"}:
            candidates.append((3, index, message or f"{result.event} hook blocked: {result.command}"))
        if result.permission_decision in {"deny", "denied"}:
            candidates.append((3, index, message or f"{result.event} hook denied tool use: {result.command}"))
        if result.permission_decision == "ask" and not assume_yes:
            candidates.append((2, index, message or f"{result.event} hook requires approval: {result.command}"))
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item[0], -item[1]))[2]


def hook_updated_input(results: Iterable[HookResult]) -> dict[str, Any]:
    updated: dict[str, Any] = {}
    for result in results:
        if result.updated_input:
            updated.update(result.updated_input)
    return updated


def _make_hook_result(
    *,
    event: str,
    matcher: str,
    command: str,
    returncode: int,
    stdout: str,
    stderr: str,
    skipped: bool = False,
) -> HookResult:
    output = _parse_hook_output(stdout, stderr)
    decision = _normalize_decision(output.get("decision")) if output else None
    system_message = ""
    permission_decision = None
    updated_input = None
    if output:
        if output.get("continue") is False and decision is None:
            decision = "block"
        system_message = str(output.get("systemMessage") or output.get("reason") or "")
        hook_specific = output.get("hookSpecificOutput")
        if isinstance(hook_specific, dict):
            permission_decision = _normalize_decision(hook_specific.get("permissionDecision"))
            candidate = hook_specific.get("updatedInput")
            if isinstance(candidate, dict):
                updated_input = candidate
        candidate = output.get("updatedInput")
        if isinstance(candidate, dict):
            updated_input = {**(updated_input or {}), **candidate}
        if permission_decision is None:
            permission_decision = _normalize_decision(output.get("permissionDecision"))
    if returncode == 2 and decision is None:
        decision = "block"
    return HookResult(
        event=event,
        matcher=matcher,
        command=command,
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        skipped=skipped,
        output=output,
        decision=decision,
        system_message=system_message,
        permission_decision=permission_decision,
        updated_input=updated_input,
    )


def _invalid_hook_result(event: str, matcher: str, handler_type: str, message: str) -> HookResult:
    return HookResult(
        event=event, matcher=matcher, command=f"invalid:{handler_type}", returncode=1,
        stdout="", stderr=message, decision="block", system_message=message,
    )


def _fail_closed_handler_result(result: HookResult) -> HookResult:
    if result.decision is None:
        result.decision = "block"
    if not result.system_message:
        result.system_message = result.stderr.strip() or result.stdout.strip()
    return result


def _parse_hook_output(stdout: str, stderr: str) -> dict[str, Any] | None:
    for text in [stdout, stderr, f"{stdout}\n{stderr}"]:
        parsed = _parse_first_json_object(text)
        if parsed is not None:
            return parsed
    return None


def _parse_first_json_object(text: str) -> dict[str, Any] | None:
    for line in reversed([line.strip() for line in text.splitlines() if line.strip()]):
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _normalize_decision(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


def _matches(pattern: str, value: str) -> bool:
    if pattern == "":
        return True
    try:
        return re.search(pattern, value) is not None
    except re.error:
        return pattern == value


def _plugin_root_for_settings(path: Path) -> Path | None:
    for parent in [path.parent, *path.parents]:
        if (parent / ".claude-plugin" / "plugin.json").exists():
            return parent.resolve()
    return None


def _hook_script_root(path: Path, plugin_root: Path | None, project_root: Path) -> Path:
    if plugin_root is not None:
        return plugin_root.resolve()
    for parent in [path.parent, *path.parents]:
        if parent.name == ".claude":
            return parent.parent.resolve()
    if path.parent.name == "hooks":
        return path.parent.parent.resolve()
    return project_root.resolve()


def _expand_plugin_root(value: str, plugin_root: Path | None) -> str:
    if plugin_root is None:
        return value
    return value.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin_root)).replace("$CLAUDE_PLUGIN_ROOT", str(plugin_root))


def _plugin_root_for_rule_source(rule: str, sources: list[HookSource]) -> Path | None:
    if "CLAUDE_PLUGIN_ROOT" not in rule:
        return None
    for source in sources:
        if source.plugin_root is not None:
            return source.plugin_root
    return None


def _tool_rule_matches(rule: str, tool_name: str, parameters: dict[str, Any]) -> bool:
    rule = rule.strip()
    if not rule:
        return False
    if rule == tool_name:
        return True
    if not rule.startswith(f"{tool_name}("):
        return False
    inner = rule.removeprefix(f"{tool_name}(").removesuffix(")")
    subject = _rule_subject(tool_name, parameters)
    regex = re.escape(inner).replace("\\*", ".*")
    return re.fullmatch(regex, subject) is not None or re.match(regex, subject) is not None


def _rule_subject(tool_name: str, parameters: dict[str, Any]) -> str:
    if tool_name == "Bash":
        return str(parameters.get("command", ""))
    if tool_name == "WebFetch":
        return str(parameters.get("url", ""))
    if tool_name in {"Read", "Write", "Edit", "MultiEdit"}:
        return str(parameters.get("path", ""))
    if tool_name == "mcp":
        return str(parameters.get("tool", ""))
    return " ".join(f"{key}={value}" for key, value in sorted(parameters.items()))
