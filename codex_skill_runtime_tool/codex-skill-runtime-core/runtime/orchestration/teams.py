from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Tuple

from runtime.state.database import StateDatabase


@dataclass(frozen=True)
class Team:
    id: str; name: str; lead: str; members: Tuple[str, ...]; ownership: Mapping[str, str]; status: str
    member_status: Mapping[str, str]


@dataclass(frozen=True)
class TeamMessage:
    id: str; team_id: str; sender: str; recipient: str; body: str; payload: Mapping[str, Any]
    kind: str; acked_by: Tuple[str, ...]


class TeamService:
    def __init__(self, database): self.database=database; self.database.initialize()
    def create(self,name,*,lead,members):
        values=tuple(dict.fromkeys(members))
        if lead not in values: raise ValueError("team lead must be a member")
        team_id=str(uuid.uuid4()); now=_now()
        with self.database.transaction(write=True) as c:
            c.execute("INSERT INTO teams_v3 VALUES(?,?,?,?,?,?,?,?)",(team_id,name,lead,_json(values),"{}","ACTIVE",now,now))
            c.executemany(
                "INSERT INTO team_members_v16(team_id,member,status,reason,updated_at) VALUES(?,?,?,?,?)",
                ((team_id, member, "ONLINE", "", now) for member in values),
            )
        return self.get(team_id)
    def get(self,team_id):
        with self.database.transaction() as c: row=c.execute("SELECT * FROM teams_v3 WHERE id=?",(team_id,)).fetchone()
        if row is None: raise KeyError(team_id)
        members = tuple(json.loads(row["members_json"]))
        with self.database.transaction() as c:
            statuses = {item["member"]: item["status"] for item in c.execute(
                "SELECT member,status FROM team_members_v16 WHERE team_id=?", (team_id,),
            )}
        return Team(row["id"],row["name"],row["lead"],members,json.loads(row["ownership_json"]),row["status"],
                    {member: statuses.get(member, "ONLINE") for member in members})
    def assign(self,team_id,task_id,owner):
        team=self.get(team_id)
        if owner not in team.members: raise ValueError("owner is not a team member")
        if team.member_status.get(owner) != "ONLINE": raise ValueError("owner is not online")
        ownership=dict(team.ownership); ownership[task_id]=owner
        with self.database.transaction(write=True) as c:
            c.execute("UPDATE teams_v3 SET ownership_json=?,updated_at=? WHERE id=?",(_json(ownership),_now(),team_id))
    def send(self,team_id,*,sender,recipient,body,idempotency_key,payload=None,kind="message"):
        team=self.get(team_id)
        if sender not in team.members or recipient not in team.members: raise ValueError("unknown team member")
        if team.member_status.get(sender) != "ONLINE": raise ValueError("sender is not online")
        if team.member_status.get(recipient) != "ONLINE": raise ValueError("recipient is not online")
        with self.database.transaction(write=True) as c:
            existing=c.execute("SELECT * FROM team_messages_v3 WHERE team_id=? AND idempotency_key=?",(team_id,idempotency_key)).fetchone()
            if existing is None:
                message_id=str(uuid.uuid4())
                c.execute("INSERT INTO team_messages_v3 VALUES(?,?,?,?,?,?,?,?,?,?)",(message_id,team_id,sender,recipient,body,_json(payload or {}),kind,idempotency_key,"[]",_now()))
                existing=c.execute("SELECT * FROM team_messages_v3 WHERE id=?",(message_id,)).fetchone()
        return _message(existing)
    def handoff(self,team_id,task_id,*,sender,recipient,payload,idempotency_key):
        team=self.get(team_id)
        if team.ownership.get(task_id)!=sender: raise ValueError("sender does not own task")
        message=self.send(team_id,sender=sender,recipient=recipient,body=f"handoff:{task_id}",payload=payload,kind="handoff",idempotency_key=idempotency_key)
        self.assign(team_id,task_id,recipient); return message
    def ack(self,team_id,message_id,member):
        message=self.get_message(message_id); team=self.get(team_id)
        if member not in team.members: raise ValueError("unknown team member")
        acked=tuple(sorted(set(message.acked_by)|{member}))
        with self.database.transaction(write=True) as c: c.execute("UPDATE team_messages_v3 SET acked_by_json=? WHERE id=? AND team_id=?",(_json(acked),message_id,team_id))
    def get_message(self,message_id):
        with self.database.transaction() as c: row=c.execute("SELECT * FROM team_messages_v3 WHERE id=?",(message_id,)).fetchone()
        if row is None: raise KeyError(message_id)
        return _message(row)
    def replace_member(self, team_id, member, replacement):
        team = self.get(team_id)
        if member not in team.members:
            raise ValueError("member is not on the team")
        if replacement in team.members:
            raise ValueError("replacement is already on the team")
        members = tuple(replacement if value == member else value for value in team.members)
        ownership = {task: replacement if owner == member else owner for task, owner in team.ownership.items()}
        lead = replacement if team.lead == member else team.lead
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE teams_v3 SET lead=?,members_json=?,ownership_json=?,updated_at=? WHERE id=?",
                (lead, _json(members), _json(ownership), _now(), team_id),
            )
            connection.execute(
                "DELETE FROM team_members_v16 WHERE team_id=? AND member=?", (team_id, member),
            )
            connection.execute(
                "INSERT INTO team_members_v16(team_id,member,status,reason,updated_at) VALUES(?,?,?,?,?)",
                (team_id, replacement, "ONLINE", "", _now()),
            )
        return self.get(team_id)
    def set_member_status(self, team_id, member, status, *, reason=""):
        team = self.get(team_id)
        if member not in team.members:
            raise ValueError("member is not on the team")
        normalized = str(status).upper()
        if normalized not in {"ONLINE", "OFFLINE", "FAILED"}:
            raise ValueError("member status must be ONLINE, OFFLINE, or FAILED")
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO team_members_v16(team_id,member,status,reason,updated_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(team_id,member) DO UPDATE SET status=excluded.status,reason=excluded.reason,"
                "updated_at=excluded.updated_at",
                (team_id, member, normalized, str(reason), _now()),
            )
        return self.get(team_id)
    def close(self, team_id):
        with self.database.transaction(write=True) as connection:
            connection.execute(
                "UPDATE teams_v3 SET status='CLOSED',updated_at=? WHERE id=? AND status='ACTIVE'",
                (_now(), team_id),
            )
        return self.get(team_id)


def _message(row): return TeamMessage(row["id"],row["team_id"],row["sender"],row["recipient"],row["body"],json.loads(row["payload_json"]),row["kind"],tuple(json.loads(row["acked_by_json"])))
def _json(value): return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))
def _now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
