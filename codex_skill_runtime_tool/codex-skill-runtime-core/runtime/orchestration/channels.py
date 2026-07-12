from __future__ import annotations
import json,uuid
from dataclasses import dataclass, field
from datetime import datetime,timezone
from typing import Any,Mapping
from runtime.state.repository import StateRepository
from runtime.state.blobs import BlobStore
class PairingError(ValueError): pass
@dataclass(frozen=True)
class Channel: id:str; name:str; identity:Mapping[str,Any]; pairing:Mapping[str,Any]; next_offset:int
@dataclass(frozen=True)
class ChannelAttachment:
 name:str
 media_type:str
 content:bytes=field(default=b"",repr=False,compare=False)
 digest:str=""
 size_bytes:int=0
@dataclass(frozen=True)
class ChannelEvent:
 id:str
 channel_id:str
 event_id:str
 sender:str
 payload:Mapping[str,Any]
 offset:int
 acked:bool
 identity:Mapping[str,Any]=field(default_factory=dict)
 session_id:str=""
 attachments:tuple[ChannelAttachment,...]=()
class ChannelService:
 def __init__(self,database):
  self.database=database; self.database.initialize()
  self.blobs=BlobStore(self.database.state_root,self.database)
 def create(self,name,*,identity,pairing):
  channel_id=str(uuid.uuid4()); now=_now()
  with self.database.transaction(write=True) as c: c.execute("INSERT INTO channels_v4 VALUES(?,?,?,?,?,?,?)",(channel_id,name,_json(identity),_json(pairing),1,now,now))
  return self.get(channel_id)
 def get(self,channel_id):
  with self.database.transaction() as c: row=c.execute("SELECT * FROM channels_v4 WHERE id=?",(channel_id,)).fetchone()
  if row is None: raise KeyError(channel_id)
  return Channel(row["id"],row["name"],json.loads(row["identity_json"]),json.loads(row["pairing_json"]),row["next_offset"])
 def ingest(self,channel_id,*,event_id,sender,payload,attachments=()):
  channel=self.get(channel_id); allowed=channel.pairing.get("senders",[])
  if allowed and sender not in allowed: raise PairingError(f"sender is not paired: {sender}")
  normalized=[]
  for attachment in attachments:
   if not isinstance(attachment,ChannelAttachment): raise TypeError("channel attachments must be ChannelAttachment values")
   blob=self.blobs.put(attachment.content,media_type=attachment.media_type)
   normalized.append({"name":attachment.name,"media_type":attachment.media_type,"digest":blob.digest,"size_bytes":blob.size_bytes})
  stored_payload=dict(payload)
  if normalized: stored_payload["_runtime_attachments"]=normalized
  stored_payload["_runtime_channel_identity"]=dict(channel.identity)
  with self.database.transaction(write=True) as c:
   row=c.execute("SELECT * FROM channel_events_v4 WHERE channel_id=? AND event_id=?",(channel_id,event_id)).fetchone()
   if row is None:
    item_id=str(uuid.uuid4()); offset=c.execute("SELECT next_offset FROM channels_v4 WHERE id=?",(channel_id,)).fetchone()[0]
    c.execute("INSERT INTO channel_events_v4 VALUES(?,?,?,?,?,?,?,?)",(item_id,channel_id,event_id,sender,_json(stored_payload),offset,0,_now()))
    c.execute("UPDATE channels_v4 SET next_offset=?,updated_at=? WHERE id=?",(offset+1,_now(),channel_id))
    row=c.execute("SELECT * FROM channel_events_v4 WHERE id=?",(item_id,)).fetchone()
  event=_event(row); session_id=str(channel.identity.get("session_id") or "")
  if session_id:
   repository=StateRepository(self.database); session=repository.get_session(session_id)
   if session and str(session["status"]).lower() in {"created","running","waiting_user","queued","answered"}:
    repository.append_event(session_id,"channel.event",f"Channel {channel.name} event",{
     "channel_id":channel_id,"channel":channel.name,"event_id":event_id,"sender":sender,
     "offset":event.offset,"payload":dict(event.payload),
    },idempotency_key=f"channel:{channel_id}:{event_id}")
  return event
 def read_attachment(self,digest): return self.blobs.get(digest)
 def ack(self,channel_id,event_id):
  with self.database.transaction(write=True) as c: c.execute("UPDATE channel_events_v4 SET acked=1 WHERE channel_id=? AND event_id=?",(channel_id,event_id))
 def replay(self,channel_id,*,after_offset=0):
  with self.database.transaction() as c: rows=c.execute("SELECT * FROM channel_events_v4 WHERE channel_id=? AND offset>? ORDER BY offset",(channel_id,after_offset)).fetchall()
  return tuple(_event(row) for row in rows)
def _event(row):
 payload=json.loads(row["payload_json"])
 identity=payload.pop("_runtime_channel_identity",{})
 raw_attachments=payload.pop("_runtime_attachments",())
 attachments=tuple(ChannelAttachment(item["name"],item["media_type"],digest=item["digest"],size_bytes=item["size_bytes"]) for item in raw_attachments)
 return ChannelEvent(row["id"],row["channel_id"],row["event_id"],row["sender"],payload,row["offset"],bool(row["acked"]),identity,str(identity.get("session_id") or ""),attachments)
def _json(v): return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":"))
def _now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
