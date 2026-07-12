from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Tuple


class GoalValidationError(ValueError):
    pass


@dataclass(frozen=True)
class Goal:
    id: str
    name: str
    objective: str
    conditions: Tuple[Mapping[str, Any], ...]
    evidence: Mapping[str, Any]
    budget: Mapping[str, Any]
    usage: Mapping[str, Any]
    deadline: Optional[str]
    blocker_policy: Mapping[str, Any]
    status: str


class GoalService:
    def __init__(self, database) -> None:
        self.database = database
        self.database.initialize()

    def create(self, name, *, objective, conditions, budget, deadline, blocker_policy):
        if deadline:
            _parse_time(deadline)
        goal_id = str(uuid.uuid4())
        now = _now()
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO goals_v3 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (goal_id, name, objective, _json(conditions), "{}", _json(budget), "{}", deadline,
                 _json(blocker_policy), "ACTIVE", now, now),
            )
        return self.get(goal_id)

    def get(self, goal_id):
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM goals_v3 WHERE id=?", (goal_id,)).fetchone()
        if row is None:
            raise KeyError(goal_id)
        return Goal(row["id"], row["name"], row["objective"], tuple(json.loads(row["conditions_json"])),
                    json.loads(row["evidence_json"]), json.loads(row["budget_json"]),
                    json.loads(row["usage_json"]), row["deadline"],
                    json.loads(row["blocker_policy_json"]), row["status"])

    def progress(self, goal_id, **increments):
        goal = self.get(goal_id)
        usage = dict(goal.usage)
        for key, value in increments.items():
            usage[key] = int(usage.get(key, 0)) + int(value)
        status = goal.status
        if any(key in usage and usage[key] > int(limit) for key, limit in goal.budget.items()):
            status = "FAILED"
        self._update(goal_id, usage=usage, status=status)
        return self.get(goal_id)

    def evaluate(self, goal_id, *, now=None, blockers=()):
        goal = self.get(goal_id)
        status = goal.status
        current = _parse_time(now) if isinstance(now, str) else (now or datetime.now(timezone.utc))
        if goal.deadline and current > _parse_time(goal.deadline):
            status = "FAILED"
        if blockers:
            mode = goal.blocker_policy.get("mode", "block")
            status = "FAILED" if mode == "fail" else "BLOCKED"
        if status != goal.status:
            self._update(goal_id, status=status)
        return self.get(goal_id)

    def add_evidence(self, goal_id, *, condition_id, evidence_id, verified):
        goal = self.get(goal_id)
        evidence = dict(goal.evidence)
        evidence.setdefault(condition_id, [])
        evidence[condition_id].append({"id": evidence_id, "verified": bool(verified)})
        self._update(goal_id, evidence=evidence)

    def complete(self, goal_id):
        goal = self.evaluate(goal_id)
        if goal.status != "ACTIVE":
            raise GoalValidationError(f"goal is not active: {goal.status}")
        missing = [condition["id"] for condition in goal.conditions
                   if not any(item.get("verified") for item in goal.evidence.get(condition["id"], []))]
        if missing:
            raise GoalValidationError(f"goal conditions lack verified evidence: {', '.join(missing)}")
        self._update(goal_id, status="COMPLETED")
        return self.get(goal_id)

    def _update(self, goal_id, *, usage=None, evidence=None, status=None) -> None:
        fields, values = [], []
        if usage is not None:
            fields.append("usage_json=?")
            values.append(_json(usage))
        if evidence is not None:
            fields.append("evidence_json=?")
            values.append(_json(evidence))
        if status is not None:
            fields.append("status=?")
            values.append(status)
        fields.append("updated_at=?")
        values.extend((_now(), goal_id))
        with self.database.transaction(write=True) as connection:
            connection.execute(f"UPDATE goals_v3 SET {','.join(fields)} WHERE id=?", values)


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("goal deadline must include timezone")
    return parsed


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
