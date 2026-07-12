from __future__ import annotations

import contextlib
import sys
import tempfile
import time
import unittest
import os
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from runtime.hooks import HookDispatcher
from runtime.session import RuntimeSession
from runtime.tool_executor import ToolExecutor
from runtime.services.process_sessions import ProcessSessionService
from runtime.state.database import StateDatabase


class ToolRuntimeMatrixTests(unittest.TestCase):
    def _executor(self, root: Path) -> ToolExecutor:
        settings = root / ".claude" / "settings.json"
        return ToolExecutor(
            project_root=root,
            hooks=HookDispatcher(settings, root),
            session=RuntimeSession(root, "tool-matrix"),
            assume_yes=True,
        )

    def test_bash_timeout_returns_diagnostic_error_instead_of_escaping(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            executor = self._executor(Path(raw_tmp))
            result = executor.execute({
                "tool": "bash",
                "parameters": {
                    "command": f"{sys.executable} -c 'import time; time.sleep(30)'",
                    "timeout": 1,
                },
            })

        self.assertEqual("ERROR", result.status)
        self.assertEqual("TIMEOUT", result.data["error_type"])
        self.assertEqual(1, result.data["timeout_seconds"])

    @unittest.skipIf(os.name == "nt", "POSIX process-group liveness probe")
    def test_bash_timeout_terminates_descendant_process_group(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            pid_path = root / "child.pid"
            executor = self._executor(root)
            command = (
                f"{sys.executable} -c \"import os,time,pathlib; "
                f"pathlib.Path(r'{pid_path}').write_text(str(os.getpid())); time.sleep(30)\""
            )
            result = executor.execute({
                "tool": "bash", "parameters": {"command": command, "timeout": 1},
            })
            deadline = time.monotonic() + 2
            while not pid_path.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            child_pid = int(pid_path.read_text(encoding="utf-8"))
            alive = True
            deadline = time.monotonic() + 2
            while alive and time.monotonic() < deadline:
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    alive = False
                else:
                    time.sleep(0.02)

        self.assertEqual("ERROR", result.status)
        self.assertFalse(alive, f"timed-out child process {child_pid} is still alive")

    def test_large_unicode_file_read_edit_and_search_preserve_content(self) -> None:
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            source = root / "large.txt"
            source.write_text(("section alpha unicode: \u6d4b\u8bd5\n" * 10000) + "NEEDLE\n", encoding="utf-8")
            executor = self._executor(root)

            read = executor.execute({
                "tool": "read_file", "parameters": {"path": "large.txt", "max_chars": 300000},
            })
            edited = executor.execute({
                "tool": "edit_file",
                "parameters": {"path": "large.txt", "old_string": "NEEDLE", "new_string": "FOUND"},
            })
            searched = executor.execute({
                "tool": "grep", "parameters": {"pattern": "FOUND", "path": "large.txt"},
            })

        self.assertEqual("OK", read.status)
        self.assertIn("\u6d4b\u8bd5", read.data["content"])
        self.assertEqual("OK", edited.status)
        self.assertEqual("OK", searched.status)
        self.assertIn("FOUND", json.dumps(searched.data))

    def test_web_fetch_and_browser_preserve_url_and_long_result_artifact(self) -> None:
        body = ("LONG-CONTENT-" * 12000).encode("utf-8")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as raw_tmp:
                root = Path(raw_tmp)
                executor = self._executor(root)
                url = f"http://127.0.0.1:{server.server_port}/long"
                fetched = executor.execute({
                    "tool": "web_fetch", "parameters": {"url": url, "max_bytes": len(body)},
                })
                browsed = executor.execute({
                    "tool": "web_browser", "parameters": {"operation": "open", "url": url,
                                                               "max_bytes": len(body)},
                })
                replacement = fetched.data["_large_result_replacements"][0]
                persisted = Path(replacement["path"]).read_text(encoding="utf-8")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual("OK", fetched.status)
        self.assertEqual(url, fetched.data["url"])
        self.assertIn("LONG-CONTENT", persisted)
        self.assertEqual("OK", browsed.status)
        self.assertEqual(url, browsed.data["url"])

    def test_interactive_process_accepts_multiple_inputs_and_stops_cleanly(self) -> None:
        code = (
            "import sys\n"
            "for line in sys.stdin:\n"
            " print('reply:'+line.strip(), flush=True)\n"
        )
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            service = ProcessSessionService(StateDatabase(root / "state"))
            session = service.start([sys.executable, "-u", "-c", code], cwd=root)
            service.write(session.id, "one\n")
            first = service.read_until(session.id, "reply:one", timeout_seconds=2)
            service.write(session.id, "two\n")
            second = service.read_until(session.id, "reply:two", timeout_seconds=2)
            stopped = service.stop(session.id, reason="complete")

        self.assertIn("reply:one", first.stdout)
        self.assertIn("reply:two", second.stdout)
        self.assertEqual("STOPPED", stopped.status)
        self.assertFalse(service.is_alive(session.id))

    def test_process_stop_waits_for_terminal_persistence_thread(self) -> None:
        class BlockingDatabase(StateDatabase):
            def __init__(self, root):
                super().__init__(root)
                self.armed = False
                self.waiter_started = threading.Event()
                self.release_waiter = threading.Event()

            @contextlib.contextmanager
            def transaction(self, *, write=False):
                if write and self.armed and threading.current_thread().name != "process-stopper":
                    self.waiter_started.set()
                    self.release_waiter.wait(timeout=2)
                with super().transaction(write=write) as connection:
                    yield connection

        code = "import sys\nfor line in sys.stdin: pass\n"
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            database = BlockingDatabase(root / "state")
            service = ProcessSessionService(database)
            session = service.start([sys.executable, "-u", "-c", code], cwd=root)
            database.armed = True
            stopped = []
            stopper = threading.Thread(
                target=lambda: stopped.append(service.stop(session.id, reason="complete")),
                name="process-stopper",
            )
            stopper.start()
            self.assertTrue(database.waiter_started.wait(timeout=2))
            stopper.join(timeout=0.1)
            returned_before_persistence = not stopper.is_alive()
            database.release_waiter.set()
            stopper.join(timeout=2)

        self.assertFalse(returned_before_persistence)
        self.assertFalse(stopper.is_alive())
        self.assertEqual("STOPPED", stopped[0].status)


if __name__ == "__main__":
    unittest.main()
