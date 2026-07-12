from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class Automation:
    id: str
    name: str
    trigger: Mapping[str, Any]
    next_run_at: float
    timezone: str
    missed_run_policy: str
    concurrency_policy: str
    workflow_ref: str
    active_run_id: Optional[str]


@dataclass(frozen=True)
class AutomationRun:
    id: str
    automation_id: str
    status: str
    scheduled_at: float
    started_at: float
    finished_at: Optional[float]


@dataclass(frozen=True)
class AutomationExecution:
    automation: Automation
    automation_run: AutomationRun
    workflow: Any


class AutomationService:
    def __init__(self, database) -> None:
        self.database = database
        self.database.initialize()
        self._reconcile_interrupted_runs()

    def _reconcile_interrupted_runs(self) -> None:
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE automation_runs_v4 SET status='FAILED',finished_at=started_at "
                "WHERE status='RUNNING'",
            )
            connection.execute(
                "UPDATE automations_v4 SET active_run_id=NULL,updated_at=? "
                "WHERE active_run_id IS NOT NULL",
                (now,),
            )

    def create(self, name, *, trigger, next_run_at, timezone, missed_run_policy,
               concurrency_policy, workflow_ref):
        try:
            ZoneInfo(timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"unknown timezone: {timezone}") from exc
        if missed_run_policy not in {"skip", "run_once", "catch_up"}:
            raise ValueError(f"unknown missed-run policy: {missed_run_policy}")
        if concurrency_policy not in {"forbid", "allow"}:
            raise ValueError(f"unknown concurrency policy: {concurrency_policy}")
        seconds = float(trigger.get("seconds", 0))
        if trigger.get("type") == "interval" and seconds <= 0:
            raise ValueError("interval trigger seconds must be positive")
        automation_id = str(uuid.uuid4())
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO automations_v4 VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (automation_id, name, _json(trigger), next_run_at, timezone, missed_run_policy,
                 concurrency_policy, workflow_ref, None, now, now),
            )
        return self.get(automation_id)

    def get(self, automation_id):
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM automations_v4 WHERE id=?", (automation_id,)).fetchone()
        if row is None:
            raise KeyError(automation_id)
        return _automation(row)

    def get_run(self, run_id):
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM automation_runs_v4 WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return _run(row)

    def due(self, *, now):
        self._advance_skipped_runs(now)
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM automations_v4 WHERE next_run_at<=? "
                "AND (active_run_id IS NULL OR concurrency_policy!='forbid') ORDER BY next_run_at,id",
                (now,),
            ).fetchall()
        return tuple(_automation(row) for row in rows)

    def _advance_skipped_runs(self, now: float) -> None:
        with self.database.transaction(write=True) as connection:
            rows = connection.execute(
                "SELECT * FROM automations_v4 WHERE missed_run_policy='skip' AND next_run_at<?",
                (now,),
            ).fetchall()
            for row in rows:
                trigger = json.loads(row["trigger_json"])
                seconds = float(trigger.get("seconds", 0))
                if seconds <= 0:
                    continue
                next_run = float(row["next_run_at"])
                while next_run <= now:
                    next_run += seconds
                connection.execute(
                    "UPDATE automations_v4 SET next_run_at=?,updated_at=? WHERE id=?",
                    (next_run, _now(), row["id"]),
                )

    def claim(self, automation_id, *, now):
        automation = self.get(automation_id)
        run_id = str(uuid.uuid4())
        with self.database.transaction(write=True) as connection:
            changed = connection.execute(
                "UPDATE automations_v4 SET active_run_id=?,updated_at=? WHERE id=? "
                "AND (active_run_id IS NULL OR concurrency_policy!='forbid')",
                (run_id, _now(), automation_id),
            ).rowcount
            if not changed:
                raise RuntimeError("automation overlap forbidden")
            connection.execute(
                "INSERT INTO automation_runs_v4 VALUES(?,?,?,?,?,?,?)",
                (run_id, automation_id, "RUNNING", automation.next_run_at, now, None, _now()),
            )
        return self.get_run(run_id)

    def complete(self, run_id, *, now, advance_past=None):
        with self.database.transaction(write=True) as connection:
            row = connection.execute("SELECT * FROM automation_runs_v4 WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            automation = connection.execute(
                "SELECT * FROM automations_v4 WHERE id=?", (row["automation_id"],),
            ).fetchone()
            trigger = json.loads(automation["trigger_json"])
            seconds = float(trigger.get("seconds", 0))
            next_run = automation["next_run_at"] + seconds
            if advance_past is not None and seconds > 0:
                while next_run <= float(advance_past):
                    next_run += seconds
            connection.execute(
                "UPDATE automation_runs_v4 SET status='COMPLETED',finished_at=? WHERE id=?",
                (now, run_id),
            )
            connection.execute(
                "UPDATE automations_v4 SET active_run_id=NULL,next_run_at=?,updated_at=? WHERE id=?",
                (next_run, _now(), row["automation_id"]),
            )
        return self.get_run(run_id)

    def fail(self, run_id, *, now):
        with self.database.transaction(write=True) as connection:
            row = connection.execute("SELECT * FROM automation_runs_v4 WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            connection.execute(
                "UPDATE automation_runs_v4 SET status='FAILED',finished_at=? WHERE id=? AND status='RUNNING'",
                (now, run_id),
            )
            connection.execute(
                "UPDATE automations_v4 SET active_run_id=NULL,updated_at=? WHERE id=?",
                (_now(), row["automation_id"]),
            )
        return self.get_run(run_id)


class AutomationRunner:
    """Claims due schedules and executes their registered Workflow definitions once."""

    def __init__(self, automations, workflows, *, definitions):
        self.automations = automations
        self.workflows = workflows
        self.definitions = {name: tuple(dict(node) for node in graph) for name, graph in definitions.items()}

    def tick(self, *, now):
        executions = []
        for automation in self.automations.due(now=now):
            graph = self.definitions.get(automation.workflow_ref)
            if graph is None:
                raise KeyError(f"unknown automation workflow: {automation.workflow_ref}")
            run = self.automations.claim(automation.id, now=now)
            try:
                workflow = self.workflows.run(self.workflows.create(automation.workflow_ref, graph).id)
                if workflow.status != "SUCCESS":
                    self.automations.fail(run.id, now=now)
                else:
                    self.automations.complete(run.id, now=now, advance_past=now)
                executions.append(AutomationExecution(
                    automation, self.automations.get_run(run.id), workflow,
                ))
            except Exception:
                self.automations.fail(run.id, now=now)
                raise
        return tuple(executions)


def _automation(row):
    return Automation(row["id"], row["name"], json.loads(row["trigger_json"]), row["next_run_at"],
                      row["timezone"], row["missed_run_policy"], row["concurrency_policy"],
                      row["workflow_ref"], row["active_run_id"])


def _run(row):
    return AutomationRun(row["id"], row["automation_id"], row["status"], row["scheduled_at"],
                         row["started_at"], row["finished_at"])


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
