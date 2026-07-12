from __future__ import annotations

import json
import os
import signal
import sys
import textwrap
import time
import unittest
import tempfile
import threading
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.tools.mcp.session import McpSession, McpSessionSupervisor
from runtime.adapters.tools.mcp.tasks import McpTaskLedger
from runtime.state.database import StateDatabase


SERVER = r'''
import json, sys
initialized = 0
def send(value): print(json.dumps(value), flush=True)
for line in sys.stdin:
    msg=json.loads(line)
    method=msg.get('method')
    if method=='initialize':
        initialized += 1
        send({'jsonrpc':'2.0','id':msg['id'],'result':{'protocolVersion':'2025-11-25','serverInfo':{'name':'fixture','version':'1'},'instructions':'Use fixture tools.','capabilities':{'tools':{'listChanged':True},'resources':{},'prompts':{},'completion':{},'tasks':{}}}})
    elif method=='notifications/initialized': pass
    elif method=='tools/list': send({'jsonrpc':'2.0','id':msg['id'],'result':{'tools':[{'name':'echo','inputSchema':{'type':'object'},'annotations':{'readOnlyHint':True}}]}})
    elif method=='resources/list': send({'jsonrpc':'2.0','id':msg['id'],'result':{'resources':[{'uri':'fixture://one','name':'one'}]}})
    elif method=='resources/templates/list': send({'jsonrpc':'2.0','id':msg['id'],'result':{'resourceTemplates':[{'uriTemplate':'fixture://{id}','name':'item'}]}})
    elif method=='resources/read': send({'jsonrpc':'2.0','id':msg['id'],'result':{'contents':[{'uri':msg['params']['uri'],'text':'hello'},{'uri':'fixture://binary','blob':'aGVsbG8=','mimeType':'application/octet-stream'}]}})
    elif method=='resources/subscribe': send({'jsonrpc':'2.0','id':msg['id'],'result':{}})
    elif method=='resources/unsubscribe': send({'jsonrpc':'2.0','id':msg['id'],'result':{}})
    elif method=='prompts/list': send({'jsonrpc':'2.0','id':msg['id'],'result':{'prompts':[{'name':'brief','arguments':[{'name':'topic','required':True}]}]}})
    elif method=='prompts/get': send({'jsonrpc':'2.0','id':msg['id'],'result':{'description':'brief','messages':[{'role':'user','content':{'type':'text','text':msg['params']['arguments']['topic']}}]}})
    elif method=='completion/complete': send({'jsonrpc':'2.0','id':msg['id'],'result':{'completion':{'values':['alpha'],'total':1,'hasMore':False}}})
    elif method=='tools/call':
        send({'jsonrpc':'2.0','method':'notifications/progress','params':{'progressToken':'p1','progress':1,'total':1}})
        send({'jsonrpc':'2.0','id':100,'method':'sampling/createMessage','params':{'messages':[{'role':'user','content':{'type':'text','text':'sample'}}],'maxTokens':10}})
        sample=json.loads(sys.stdin.readline())
        send({'jsonrpc':'2.0','id':101,'method':'elicitation/create','params':{'message':'Continue?','requestedSchema':{'type':'object'}}})
        elicitation=json.loads(sys.stdin.readline())
        send({'jsonrpc':'2.0','id':msg['id'],'result':{'content':[{'type':'text','text':sample['result']['content']['text']+':'+elicitation['result']['action']}], 'isError':False}})
    elif method=='tasks/get': send({'jsonrpc':'2.0','id':msg['id'],'result':{'task':{'taskId':msg['params']['taskId'],'status':'working'}}})
    elif method=='tasks/cancel': send({'jsonrpc':'2.0','id':msg['id'],'result':{'task':{'taskId':msg['params']['taskId'],'status':'cancelled'}}})
    elif method=='logging/setLevel': send({'jsonrpc':'2.0','id':msg['id'],'result':{}})
    elif method=='fixture/initialized-count': send({'jsonrpc':'2.0','id':msg['id'],'result':{'count':initialized}})
'''


class McpSessionTests(unittest.TestCase):
    def test_close_terminates_owned_stdio_process_tree_without_hanging(self) -> None:
        server = r'''
import json, pathlib, subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import pathlib,signal,sys,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); pathlib.Path(sys.argv[1]).write_text("ready"); time.sleep(30)', sys.argv[2]])
while not pathlib.Path(sys.argv[2]).exists(): time.sleep(0.01)
pathlib.Path(sys.argv[1]).write_text(str(child.pid))
for line in sys.stdin:
 msg=json.loads(line)
 if msg.get('method')=='initialize':
  print(json.dumps({'jsonrpc':'2.0','id':msg['id'],'result':{'protocolVersion':'2025-11-25','capabilities':{}}}), flush=True)
'''
        with tempfile.TemporaryDirectory() as raw_tmp:
            child_pid_path = Path(raw_tmp) / "child.pid"
            child_ready_path = Path(raw_tmp) / "child.ready"
            session = McpSession.stdio(
                [sys.executable, "-c", textwrap.dedent(server), str(child_pid_path),
                 str(child_ready_path)],
                protocol_versions=("2025-11-25",), timeout_seconds=2,
            )
            session.initialize()
            deadline = time.monotonic() + 2
            while not child_pid_path.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            child_pid = int(child_pid_path.read_text())
            closer = threading.Thread(target=session.close, daemon=True)
            closer.start()
            closer.join(timeout=4)
            returned = not closer.is_alive()
            try:
                os.kill(child_pid, 0)
                child_alive = True
            except ProcessLookupError:
                child_alive = False
            if child_alive:
                os.kill(child_pid, signal.SIGKILL)
            if not returned:
                closer.join(timeout=2)
            session.close()

        self.assertTrue(returned, "MCP close blocked while a descendant retained stdio pipes")
        self.assertFalse(child_alive, "MCP close left a descendant that ignored SIGTERM alive")

    def test_stateful_session_supports_bidirectional_protocol_families(self) -> None:
        samples = []
        elicitations = []
        session = McpSession.stdio(
            [sys.executable, "-c", textwrap.dedent(SERVER)], protocol_versions=("2025-11-25", "2025-03-26"),
            sampling_handler=lambda params: samples.append(params) or {
                "role": "assistant", "content": {"type": "text", "text": "sampled"}, "model": "fixture",
            },
            elicitation_handler=lambda params: elicitations.append(params) or {"action": "accept", "content": {}},
            roots_handler=lambda: [{"uri": "file:///workspace", "name": "workspace"}], timeout_seconds=3,
        )
        try:
            self.assertEqual("2025-11-25", session.initialize().protocol_version)
            self.assertEqual("Use fixture tools.", session.info.instructions)
            self.assertEqual("echo", session.list_tools()[0]["name"])
            self.assertEqual("fixture://one", session.list_resources()[0]["uri"])
            self.assertEqual("fixture://{id}", session.list_resource_templates()[0]["uriTemplate"])
            contents = session.read_resource("fixture://one")["contents"]
            self.assertEqual("hello", contents[0]["text"])
            self.assertEqual("aGVsbG8=", contents[1]["blob"])
            session.subscribe_resource("fixture://one")
            session.unsubscribe_resource("fixture://one")
            session.set_logging_level("info")
            self.assertEqual("brief", session.list_prompts()[0]["name"])
            self.assertEqual("topic", session.get_prompt("brief", {"topic": "topic"})["messages"][0]["content"]["text"])
            self.assertEqual(["alpha"], session.complete({"type": "ref/prompt", "name": "brief"}, {"name": "topic", "value": "a"})["values"])
            result = session.call_tool("echo", {"text": "hello"}, progress_token="p1")
            self.assertEqual("sampled:accept", result["content"][0]["text"])
            self.assertEqual("working", session.get_task("task-1")["status"])
            self.assertEqual("cancelled", session.cancel_task("task-1")["status"])
            self.assertEqual(1, session.request("fixture/initialized-count", {})["count"])
            self.assertEqual("notifications/progress", session.notifications[0]["method"])
        finally:
            session.close()
        self.assertEqual(1, len(samples))
        self.assertEqual(1, len(elicitations))

    def test_incompatible_protocol_is_rejected_and_handler_errors_are_correlated(self) -> None:
        server = r'''
import json, sys
def send(v): print(json.dumps(v), flush=True)
for line in sys.stdin:
 m=json.loads(line)
 if m.get('method')=='initialize': send({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'1900-01-01','capabilities':{}}})
'''
        session = McpSession.stdio([sys.executable, "-c", textwrap.dedent(server)],
                                  protocol_versions=("2025-11-25",), timeout_seconds=2)
        try:
            with self.assertRaisesRegex(Exception, "unsupported negotiated MCP version"):
                session.initialize()
        finally:
            session.close()

    def test_notifications_are_bounded_and_cancel_is_sent(self) -> None:
        server = r'''
import json, sys
pending=None
def send(v): print(json.dumps(v), flush=True)
for line in sys.stdin:
 m=json.loads(line); method=m.get('method')
 if method=='initialize': send({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'2025-11-25','capabilities':{}}})
 elif method=='notifications/initialized':
  for i in range(5): send({'jsonrpc':'2.0','method':'notifications/message','params':{'n':i}})
 elif method=='probe': send({'jsonrpc':'2.0','id':m['id'],'result':{'ok':True}})
'''
        session = McpSession.stdio([sys.executable, "-c", textwrap.dedent(server)],
                                  protocol_versions=("2025-11-25",), timeout_seconds=2,
                                  max_notifications=3)
        try:
            session.initialize()
            self.assertTrue(session.request("probe", {})["ok"])
            session.cancel_request(99, reason="stop")
            deadline = __import__("time").time() + 1
            while len(session.notifications) < 3 and __import__("time").time() < deadline:
                __import__("time").sleep(0.01)
            self.assertEqual([2, 3, 4], [item["params"]["n"] for item in session.notifications])
        finally:
            session.close()

    def test_supervisor_restarts_process_only_for_idempotent_request(self) -> None:
        server = r'''
import json, pathlib, sys
marker=pathlib.Path(sys.argv[1])
generation=int(marker.read_text())+1 if marker.exists() else 1
marker.write_text(str(generation))
def send(v): print(json.dumps(v), flush=True)
for line in sys.stdin:
 m=json.loads(line); method=m.get('method')
 if method=='initialize': send({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'2025-11-25','capabilities':{}}})
 elif method=='notifications/initialized': pass
 elif method=='probe' and generation==1: sys.exit(7)
 elif method=='probe': send({'jsonrpc':'2.0','id':m['id'],'result':{'generation':generation}})
'''
        with tempfile.TemporaryDirectory() as raw_tmp:
            marker = Path(raw_tmp) / "generation"
            supervisor = McpSessionSupervisor(
                [sys.executable, "-c", textwrap.dedent(server), str(marker)],
                protocol_versions=("2025-11-25",), timeout_seconds=1, max_reconnect_attempts=1,
                backoff_seconds=0,
            )
            try:
                result = supervisor.request("probe", {}, idempotent=True)
            finally:
                supervisor.close()
        self.assertEqual(2, result["generation"])

    def test_supervisor_does_not_replay_non_idempotent_request(self) -> None:
        class FailedSession:
            def initialize(self): return None
            def request(self, method, params): raise ConnectionError("lost")
            def close(self): pass

        starts = []
        supervisor = McpSessionSupervisor(
            ["unused"], protocol_versions=("2025-11-25",), max_reconnect_attempts=2,
            session_factory=lambda command, **kwargs: starts.append(command) or FailedSession(),
        )
        try:
            with self.assertRaises(ConnectionError):
                supervisor.request("tools/call", {}, idempotent=False)
        finally:
            supervisor.close()
        self.assertEqual(1, len(starts))

    def test_paginated_lists_preserve_metadata_and_change_notifications(self) -> None:
        server = r'''
import json, sys
def send(v): print(json.dumps(v), flush=True)
for line in sys.stdin:
 m=json.loads(line); method=m.get('method'); p=m.get('params',{})
 if method=='initialize': send({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'2025-11-25','capabilities':{'tools':{'listChanged':True}},'vendorExtension':{'x':1}}})
 elif method=='notifications/initialized': send({'jsonrpc':'2.0','method':'notifications/tools/list_changed','params':{'revision':2}})
 elif method=='tools/list' and not p.get('cursor'): send({'jsonrpc':'2.0','id':m['id'],'result':{'tools':[{'name':'one','x-meta':1}],'nextCursor':'next'}})
 elif method=='tools/list': send({'jsonrpc':'2.0','id':m['id'],'result':{'tools':[{'name':'two','icons':[{'src':'two.png'}]}]}})
'''
        session = McpSession.stdio([sys.executable, "-c", textwrap.dedent(server)],
                                  protocol_versions=("2025-11-25",), timeout_seconds=2)
        try:
            self.assertEqual(("one", "two"), tuple(item["name"] for item in session.list_tools(all_pages=True)))
            self.assertEqual({"x": 1}, session.info.extensions["vendorExtension"])
            deadline = __import__("time").time() + 1
            while not session.notifications and __import__("time").time() < deadline:
                __import__("time").sleep(0.01)
            self.assertEqual("notifications/tools/list_changed", session.notifications[0]["method"])
        finally:
            session.close()

    def test_task_ledger_commits_exactly_one_terminal_state_under_race(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            ledger = McpTaskLedger(StateDatabase(Path(raw_tmp)))
            ledger.start("task-1", server="fixture", metadata={"ttl": 60})
            barrier = threading.Barrier(3)
            results = []

            def finish(status):
                barrier.wait()
                results.append(ledger.terminal("task-1", status, {"source": status}))

            threads = [threading.Thread(target=finish, args=(status,))
                       for status in ("COMPLETED", "CANCELLED")]
            for thread in threads: thread.start()
            barrier.wait()
            for thread in threads: thread.join()
            current = ledger.get("task-1")

        self.assertIn(current.status, {"COMPLETED", "CANCELLED"})
        self.assertEqual(1, len({item.status for item in results}))

    def test_resource_prompt_and_template_lists_follow_all_pages(self) -> None:
        server = r'''
import json, sys
def send(v): print(json.dumps(v), flush=True)
for line in sys.stdin:
 m=json.loads(line); method=m.get('method'); p=m.get('params',{})
 if method=='initialize': send({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'2025-11-25','capabilities':{}}})
 elif method=='notifications/initialized': pass
 elif method=='resources/list': send({'jsonrpc':'2.0','id':m['id'],'result':{'resources':[{'uri':'r://'+('2' if p.get('cursor') else '1')}], **({} if p.get('cursor') else {'nextCursor':'n'})}})
 elif method=='resources/templates/list': send({'jsonrpc':'2.0','id':m['id'],'result':{'resourceTemplates':[{'uriTemplate':'t://'+('2' if p.get('cursor') else '1')}], **({} if p.get('cursor') else {'nextCursor':'n'})}})
 elif method=='prompts/list': send({'jsonrpc':'2.0','id':m['id'],'result':{'prompts':[{'name':'p'+('2' if p.get('cursor') else '1')}], **({} if p.get('cursor') else {'nextCursor':'n'})}})
'''
        session = McpSession.stdio([sys.executable, "-c", textwrap.dedent(server)],
                                  protocol_versions=("2025-11-25",), timeout_seconds=2)
        try:
            self.assertEqual(("r://1", "r://2"), tuple(item["uri"] for item in session.list_resources(all_pages=True)))
            self.assertEqual(("t://1", "t://2"), tuple(item["uriTemplate"] for item in session.list_resource_templates(all_pages=True)))
            self.assertEqual(("p1", "p2"), tuple(item["name"] for item in session.list_prompts(all_pages=True)))
        finally:
            session.close()

    def test_elicitation_accept_content_is_validated_against_requested_schema(self) -> None:
        server = r'''
import json, sys
def send(v): print(json.dumps(v), flush=True)
for line in sys.stdin:
 m=json.loads(line); method=m.get('method')
 if method=='initialize': send({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'2025-11-25','capabilities':{}}})
 elif method=='notifications/initialized': pass
 elif method=='probe':
  pending=m['id']; send({'jsonrpc':'2.0','id':80,'method':'elicitation/create','params':{'message':'Approve','requestedSchema':{'type':'object','required':['approved'],'properties':{'approved':{'type':'boolean'}}}}})
 elif m.get('id')==80:
  send({'jsonrpc':'2.0','id':pending,'result':{'handlerError':m.get('error',{}).get('message','')}})
'''
        session = McpSession.stdio(
            [sys.executable, "-c", textwrap.dedent(server)], protocol_versions=("2025-11-25",),
            timeout_seconds=2, elicitation_handler=lambda params: {"action": "accept", "content": {}},
        )
        try:
            result = session.request("probe", {})
        finally:
            session.close()
        self.assertIn("approved", result["handlerError"])

    def test_server_request_recursion_limit_returns_correlated_error(self) -> None:
        server = r'''
import json, sys
pending=None
def send(v): print(json.dumps(v), flush=True)
for line in sys.stdin:
 m=json.loads(line); method=m.get('method')
 if method=='initialize': send({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'2025-11-25','capabilities':{}}})
 elif method=='notifications/initialized': pass
 elif method=='probe':
  pending=m['id']; send({'jsonrpc':'2.0','id':90,'method':'sampling/createMessage','params':{'depth':3}})
 elif m.get('id')==90: send({'jsonrpc':'2.0','id':pending,'result':{'handlerError':m.get('error',{}).get('message','')}})
'''
        session = McpSession.stdio(
            [sys.executable, "-c", textwrap.dedent(server)], protocol_versions=("2025-11-25",),
            timeout_seconds=2, max_server_request_depth=2,
            sampling_handler=lambda params: {"role": "assistant", "content": {"type": "text", "text": "x"}},
        )
        try:
            result = session.request("probe", {})
        finally:
            session.close()
        self.assertIn("recursion", result["handlerError"])

    def test_long_call_progress_cancel_race_returns_one_cancelled_result(self) -> None:
        server = r'''
import json, sys
pending=None
def send(v): print(json.dumps(v), flush=True)
for line in sys.stdin:
 m=json.loads(line); method=m.get('method')
 if method=='initialize': send({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'2025-11-25','capabilities':{}}})
 elif method=='notifications/initialized': pass
 elif method=='tools/call':
  pending=m['id']; send({'jsonrpc':'2.0','method':'notifications/progress','params':{'progressToken':'p','progress':1,'total':2}})
 elif method=='notifications/cancelled' and m['params']['requestId']==pending:
  send({'jsonrpc':'2.0','id':pending,'result':{'content':[],'isError':True,'status':'cancelled'}})
'''
        session = McpSession.stdio([sys.executable, "-c", textwrap.dedent(server)],
                                  protocol_versions=("2025-11-25",), timeout_seconds=2)
        result = []
        worker = threading.Thread(target=lambda: result.append(session.call_tool(
            "slow", {}, progress_token="p",
        )))
        try:
            session.initialize()
            worker.start()
            deadline = __import__("time").time() + 1
            while not session.notifications and __import__("time").time() < deadline:
                __import__("time").sleep(0.01)
            session.cancel_request(2, reason="user")
            worker.join(timeout=2)
        finally:
            session.close()
        self.assertFalse(worker.is_alive())
        self.assertEqual("cancelled", result[0]["status"])
        self.assertEqual(1, len(result))

    def test_sampling_usage_and_elicitation_reject_cancel_round_trip(self) -> None:
        server = r'''
import json, sys
pending=None
def send(v): print(json.dumps(v), flush=True)
for line in sys.stdin:
 m=json.loads(line); method=m.get('method')
 if method=='initialize': send({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'2025-11-25','capabilities':{}}})
 elif method=='notifications/initialized': pass
 elif method=='probe':
  pending=m['id']; send({'jsonrpc':'2.0','id':70,'method':'sampling/createMessage','params':{'messages':[],'maxTokens':5}})
 elif m.get('id')==70:
  sample=m['result']; send({'jsonrpc':'2.0','id':71,'method':'elicitation/create','params':{'message':'reject','requestedSchema':{'type':'object'}}})
 elif m.get('id')==71:
  reject=m['result']; send({'jsonrpc':'2.0','id':72,'method':'elicitation/create','params':{'message':'cancel','requestedSchema':{'type':'object'}}})
 elif m.get('id')==72:
  send({'jsonrpc':'2.0','id':pending,'result':{'usage':sample['usage'],'actions':[reject['action'],m['result']['action']]}})
'''
        actions = iter(("reject", "cancel"))
        session = McpSession.stdio(
            [sys.executable, "-c", textwrap.dedent(server)], protocol_versions=("2025-11-25",),
            timeout_seconds=2,
            sampling_handler=lambda params: {
                "role": "assistant", "content": {"type": "text", "text": "sample"},
                "model": "fixture", "usage": {"inputTokens": 2, "outputTokens": 1},
            },
            elicitation_handler=lambda params: {"action": next(actions)},
        )
        try:
            result = session.request("probe", {})
        finally:
            session.close()
        self.assertEqual({"inputTokens": 2, "outputTokens": 1}, result["usage"])
        self.assertEqual(["reject", "cancel"], result["actions"])


if __name__ == "__main__":
    unittest.main()
