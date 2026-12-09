import json
import unittest

from monitor.activity import Activity, classify
from monitor.service import RunGrouper, link_delegations


class ActivityTest(unittest.TestCase):
    def test_patch_paths_and_result(self):
        activity = Activity()
        patch = "*** Begin Patch\n*** Update File: backend/api.py\n*** Add File: tests/test_api.py\n*** End Patch"
        activity.begin("apply_patch", patch, "call1", "2026-12-09T12:00:00Z")
        current = activity.snapshot()["current"][0]
        self.assertEqual(current["kind"], "edit")
        self.assertEqual(current["files"], ["backend/api.py", "tests/test_api.py"])
        activity.complete("call1", "Success. Updated the following files:\nM backend/api.py\nA tests/test_api.py", "2026-12-09T12:00:01Z")
        snapshot = activity.snapshot()
        self.assertEqual(snapshot["current"], [])
        self.assertEqual(snapshot["last"]["outcome"], "reported_success")
        self.assertEqual(snapshot["files"][0]["outcome"], "reported_success")

    def test_command_classification(self):
        self.assertEqual(classify("exec_command", json.dumps({"cmd": "pytest tests/test_api.py"}))["kind"], "test")
        self.assertEqual(classify("exec_command", json.dumps({"cmd": "cat backend/api.py"}))["kind"], "inspect")
        self.assertEqual(classify("exec_command", json.dumps({"cmd": "sed -i s/a/b/ backend/api.py"}))["kind"], "possible_edit")

    def test_wait_and_delegation(self):
        activity = Activity()
        activity.begin("spawn_agent", json.dumps({"agent_type": "executor", "message": "Build API"}), "spawn", "2026-12-09T12:00:00Z")
        activity.complete("spawn", '{"agent_id":"child"}', "2026-12-09T12:00:01Z")
        activity.begin("wait", '{"ids":["child"]}', "wait", "2026-12-09T12:00:02Z")
        agents = {"root": {"id": "root", "parent": None, "name": "Orchestrator", "home": "/work/.omx/runtime/codex-home/run1", "cwd": "/work", "pid": 42, "status": "working", "start": 10, "last": 12, "progress": {"activity": activity.snapshot()}}}
        link_delegations(agents)
        self.assertEqual(agents["child"]["parent"], "root")
        self.assertEqual(agents["child"]["task"], "Build API")
        grouper = RunGrouper(agents, {}, False)
        for agent in agents.values():
            grouper.add_agent(agent)
        groups = grouper.finish()
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["agents"][0]["display_status"], "waiting")
        self.assertEqual(groups[0]["agents"][1]["display_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
