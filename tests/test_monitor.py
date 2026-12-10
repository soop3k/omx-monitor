import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen
from unittest.mock import patch

from monitor.access import Access
from monitor.discovery import discover
from monitor.http import handler_for
from monitor.service import Monitor
from monitor.transcript import TranscriptReader


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = SimpleNamespace(
            root=[str(self.root)], codex_home=[], days=7, include_codex=False,
        )

    def rollout(self, home, thread_id, parent=None, with_tokens=True):
        path = home / "sessions" / "2026" / "12" / "09" / f"rollout-{thread_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        meta = {"id": thread_id, "cwd": str(self.root / "project")}
        if parent:
            meta["source"] = {"subagent": {"thread_spawn": {
                "parent_thread_id": parent, "agent_nickname": "Atlas", "agent_role": "executor",
            }}}

        def row(kind, payload):
            return {"timestamp": "2026-12-09T10:00:01Z", "type": kind, "payload": payload}

        rows = [
            row("session_meta", meta),
            row("event_msg", {"type": "task_started"}),
            row("response_item", {"type": "message", "role": "user", "content": [{"text": "Build API"}]}),
            row("response_item", {"type": "function_call", "name": "exec_command", "arguments": "ls", "call_id": "1"}),
            row("response_item", {"type": "function_call_output", "call_id": "1", "output": "api.py"}),
            row("response_item", {"type": "message", "role": "assistant", "content": [{"text": "API ready"}]}),
        ]
        if with_tokens:
            for count in (100, 200):
                rows.append(row("event_msg", {"type": "token_count", "info": {
                    "total_token_usage": {"total_tokens": count},
                }}))
        rows.append(row("event_msg", {"type": "task_complete"}))
        path.write_text("\n".join(map(json.dumps, rows)) + "\n{bad")
        return path

    def test_parser(self):
        path = self.rollout(self.root, "child", "root")
        agent = TranscriptReader().read(path, detail=True)
        self.assertEqual(agent["name"], "Atlas")
        self.assertEqual(agent["parent"], "root")
        self.assertEqual(agent["tokens"]["total_tokens"], 200)
        self.assertEqual(agent["status"], "idle")
        self.assertEqual(agent["malformed"], 1)
        self.assertEqual(len(agent["entries"]), 4)
        self.assertEqual(agent["summary"], "API ready")
        self.assertEqual(agent["task"], "Build API")
        self.assertEqual(agent["progress"]["tools_started"], 1)
        self.assertEqual(agent["progress"]["tools_finished"], 1)
        self.assertIn("api.py", agent["progress"]["last_result"])

    def test_unknown_usage_is_not_zero(self):
        path = self.rollout(self.root, "missing", with_tokens=False)
        self.assertIsNone(TranscriptReader().read(path)["tokens"]["total_tokens"])

    def test_grouping_and_details(self):
        home1 = self.root / "project/.omx/runtime/codex-home/omx-1"
        home2 = home1.parent / "omx-2"
        root = self.rollout(home1, "root")
        self.rollout(home1, "child", "root")
        self.rollout(home2, "other")
        processes = {12: {"pid": 12, "codex": True, "home": str(home1),
                          "cwd": str(self.root / "project"), "env": {}, "parent": 1}}
        monitor = Monitor(self.config)
        with patch("monitor.service.process_scan", return_value=(processes, {str(root): 12}, [])), \
             patch("monitor.service.discover", return_value=({home1, home2}, set(), [])):
            data = monitor.scan(force=True)
            self.assertEqual(len(data["runs"]), 1)
            self.assertTrue(data["runs"][0]["active"])
            self.assertEqual(len(data["runs"][0]["agents"]), 2)
            with self.assertRaises(LookupError):
                monitor.details("other")
            page = monitor.details("child", limit=2, tail=True)
            self.assertEqual(page["total"], 4)
            self.assertEqual(page["offset"], 2)
            self.assertEqual(page["entries"][-1]["text"], "API ready")

    def test_discovery(self):
        home = self.root / "project/.omx/runtime/codex-home/omx-1"
        self.rollout(home, "one")
        homes, _, _ = discover(self.config, {})
        self.assertIn(home, homes)

    def test_http_assets_and_api(self):
        monitor = Monitor(self.config)
        monitor.snapshot = {"runs": []}
        import time
        monitor.scanned_at = time.time()
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(monitor, Access(self.root / "no-access.json")))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        for path in ("/", "/app.js", "/styles.css", "/api/runs"):
            with urlopen(base + path, timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(response.read())
        with self.assertRaises(HTTPError) as error:
            urlopen(base + "/server.py", timeout=5)
        self.assertEqual(error.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
