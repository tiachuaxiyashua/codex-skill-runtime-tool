from __future__ import annotations

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[3]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.adapters.hosts.jsonrpc import JsonRpcError, LineJsonRpcClient


class JsonRpcClientTests(unittest.TestCase):
    def test_request_correlates_response_and_retains_notifications(self) -> None:
        script = """
import json, sys
for line in sys.stdin:
    request=json.loads(line)
    print(json.dumps({'method':'progress','params':{'id':request['id']}}), flush=True)
    print(json.dumps({'id':request['id'],'result':{'echo':request['params']}}), flush=True)
"""
        client = LineJsonRpcClient([sys.executable, "-c", textwrap.dedent(script)], timeout_seconds=2)
        try:
            result = client.request("echo", {"value": 1})
            notification = client.wait_notification("progress")
            notifications = client.drain_notifications()
        finally:
            client.close()
        self.assertEqual({"echo": {"value": 1}}, result)
        self.assertEqual("progress", notification["method"])
        self.assertEqual((), notifications)

    def test_protocol_error_is_raised(self) -> None:
        script = """
import json, sys
for line in sys.stdin:
    request=json.loads(line)
    print(json.dumps({'id':request['id'],'error':{'code':-1,'message':'bad'}}), flush=True)
"""
        with LineJsonRpcClient([sys.executable, "-c", textwrap.dedent(script)], timeout_seconds=2) as client:
            with self.assertRaises(JsonRpcError) as raised:
                client.request("bad", {})
        self.assertEqual(-1, raised.exception.code)

    def test_predicate_wait_preserves_same_method_notification_for_other_turn(self) -> None:
        script = """
import json, sys
for line in sys.stdin:
    request=json.loads(line)
    print(json.dumps({'method':'turn/completed','params':{'turn':{'id':'turn-b'}}}), flush=True)
    print(json.dumps({'method':'turn/completed','params':{'turn':{'id':'turn-a'}}}), flush=True)
    print(json.dumps({'id':request['id'],'result':{}}), flush=True)
"""
        with LineJsonRpcClient([sys.executable, "-c", textwrap.dedent(script)], timeout_seconds=2) as client:
            client.request("start", {})
            turn_a = client.wait_notification(
                "turn/completed", predicate=lambda value: value["params"]["turn"]["id"] == "turn-a",
            )
            turn_b = client.wait_notification(
                "turn/completed", predicate=lambda value: value["params"]["turn"]["id"] == "turn-b",
            )

        self.assertEqual("turn-a", turn_a["params"]["turn"]["id"])
        self.assertEqual("turn-b", turn_b["params"]["turn"]["id"])

    def test_drain_predicate_returns_only_matching_turn_and_preserves_others(self) -> None:
        script = """
import json, sys
for line in sys.stdin:
    request=json.loads(line)
    print(json.dumps({'method':'item/completed','params':{'turnId':'turn-b','item':{'text':'B'}}}), flush=True)
    print(json.dumps({'method':'item/completed','params':{'turnId':'turn-a','item':{'text':'A'}}}), flush=True)
    print(json.dumps({'id':request['id'],'result':{}}), flush=True)
"""
        with LineJsonRpcClient([sys.executable, "-c", textwrap.dedent(script)], timeout_seconds=2) as client:
            client.request("start", {})
            turn_a = client.drain_notifications(
                predicate=lambda value: value.get("params", {}).get("turnId") == "turn-a",
            )
            remaining = client.drain_notifications()

        self.assertEqual(("A",), tuple(value["params"]["item"]["text"] for value in turn_a))
        self.assertEqual(("B",), tuple(value["params"]["item"]["text"] for value in remaining))


if __name__ == "__main__":
    unittest.main()
