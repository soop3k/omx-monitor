import json
import unittest

from monitor.activity import Activity, classify
from monitor.service import RunGrouper, link_delegations, resolve_agent_status, reply_target, live_agent
from monitor.transcript import Transcript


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

    def test_file_edits_survive_later_reads_and_tests(self):
        activity = Activity()
        patch = ("*** Begin Patch\n*** Update File: backend/api.py\n@@\n-old()\n+retry()\n"
                 "*** Add File: tests/test_retry.py\n+def test_retry():\n+    pass\n*** End Patch")
        activity.begin("apply_patch", patch, "edit", "2026-12-10T12:00:00Z")
        activity.complete("edit", "Success. Updated the following files:\nM backend/api.py\nA tests/test_retry.py",
                          "2026-12-10T12:00:01Z")
        activity.begin("exec_command", json.dumps({"cmd": "cat backend/api.py"}), "read", "2026-12-10T12:00:02Z")
        activity.complete("read", "Exit code: 0", "2026-12-10T12:00:03Z")
        edits = {item["path"]: item for item in activity.snapshot()["edits"]}
        self.assertEqual(len(edits), 2)
        self.assertEqual(edits["backend/api.py"]["operation"], "update")
        self.assertEqual(edits["backend/api.py"]["added"], 1)
        self.assertEqual(edits["backend/api.py"]["removed"], 1)
        self.assertEqual(edits["backend/api.py"]["outcome"], "reported_success")
        self.assertEqual(edits["tests/test_retry.py"]["operation"], "add")
        self.assertEqual(edits["tests/test_retry.py"]["added"], 2)

    def test_possible_edit_is_not_confirmed_file_write(self):
        activity = Activity()
        activity.begin("exec_command", json.dumps({"cmd": "sed -i s/a/b/ backend/api.py"}), "edit", "1")
        activity.complete("edit", "Exit code: 0", "2")
        edit = activity.snapshot()["edits"][0]
        self.assertEqual(edit["operation"], "possible")
        self.assertEqual(edit["outcome"], "exit_0")

    def test_command_classification(self):
        self.assertEqual(classify("exec_command", json.dumps({"cmd": "pytest tests/test_api.py"}))["kind"], "test")
        self.assertEqual(classify("exec_command", json.dumps({"cmd": "cat backend/api.py"}))["kind"], "inspect")
        self.assertEqual(classify("exec_command", json.dumps({"cmd": "sed -i s/a/b/ backend/api.py"}))["kind"], "possible_edit")

    def test_stale_worker_not_active_even_when_root_running(self):
        agent = {
            "status": "working", "last": 100, "pid": 42,
            "progress": {"activity": {"current": [{"kind": "command"}]}},
        }
        self.assertEqual(resolve_agent_status(agent, True, 101)[0], "working")
        self.assertEqual(resolve_agent_status(agent, True, 100 + 34 * 3600)[0], "stale")
        self.assertEqual(resolve_agent_status({**agent, "pid": None}, False, 101)[0], "offline")
        self.assertEqual(resolve_agent_status({**agent, "team_status": "running"}, True, 1000)[0], "stale")
        self.assertEqual(resolve_agent_status({**agent, "status": "idle", "pid": None}, True, 1000)[0], "stale")

    def test_live_view_rejects_children_from_previous_turns(self):
        group = {"active": True}
        root = {"id": "root", "pid": 42, "display_status": "working", "turn_start": 100}
        old = {"id": "old", "parent": "root", "display_status": "working", "start": 60, "last": 90}
        current = {"id": "current", "parent": "root", "display_status": "working", "start": 105, "last": 110}
        agents = {item["id"]: item for item in (root, old, current)}
        self.assertFalse(live_agent(old, group, agents, 120))
        self.assertTrue(live_agent(current, group, agents, 120))
        self.assertFalse(live_agent(current, {"active": False}, agents, 120))
        self.assertFalse(live_agent(current, group, agents, 500))

    def test_completed_turn_clears_pending_tools(self):
        transcript = Transcript()
        timestamp = "2026-12-09T12:00:00Z"
        transcript.event(timestamp, {"type": "task_started"})
        transcript.response(timestamp, {"type": "function_call", "name": "wait", "call_id": "c", "arguments": "{}"})
        self.assertTrue(transcript.pending)
        transcript.event(timestamp, {"type": "task_complete"})
        self.assertEqual(transcript.status, "idle")
        self.assertFalse(transcript.pending)
        self.assertFalse(transcript.activity.snapshot()["current"])
        self.assertIsNone(transcript.turn_start)

    def test_exec_command_context(self):
        action = classify("exec", json.dumps({"action": {"command": ["bash", "-lc", "pytest tests/test_api.py"]}}))
        self.assertEqual(action["kind"], "test")
        self.assertEqual(action["files"], ["tests/test_api.py"])
        self.assertEqual(action["command"], "pytest tests/test_api.py")
        action = classify("exec", json.dumps({"cmd": "docker compose ps"}))
        self.assertEqual(action["label"], "Sprawdza kontenery Docker")
        self.assertEqual(classify("exec", "{}")["kind"], "command")

    def test_javascript_exec_wrapper_is_not_a_shell_command(self):
        raw = 'const r = await tools.exec_command({cmd:"rm -rf /tmp/test-output"}); text(r);'
        action = classify("exec", json.dumps({"code": raw}))
        self.assertEqual(action["kind"], "cleanup")
        self.assertEqual(action["files"], ["/tmp/test-output"])
        self.assertEqual(action["command"], "rm -rf /tmp/test-output")

        raw = 'const r = await tools.exec_command({cmd:"docker compose --profile checks run --rm backend pytest tests/test_api.py"}); text(r);'
        action = classify("exec", raw)
        self.assertEqual(action["kind"], "test")
        self.assertEqual(action["files"], ["tests/test_api.py"])
        self.assertNotIn("const r", action["command"])

        action = classify("exec", 'const r = await tools.exec_command({cmd: generatedCommand});')
        self.assertEqual(action["command"], "")

    def test_route_subagent_to_idle_root(self):
        root = {"id": "root", "name": "Orchestrator", "pid": 42, "path": "/tmp/log", "status": "idle"}
        child = {"id": "child", "parent": "root", "pid": 42}
        agents = {"root": root, "child": child}
        self.assertEqual(reply_target(child, agents), (root, None))
        root["status"] = "working"
        self.assertIsNotNone(reply_target(child, agents)[1])
        root["status"] = "idle"
        agents["other"] = {**root, "id": "other"}
        self.assertIsNotNone(reply_target(child, agents)[1])

    def test_shell_events_expose_command_hidden_by_outer_exec(self):
        transcript = Transcript()
        timestamp = "2026-12-09T12:00:00Z"
        transcript.response(timestamp, {"type": "function_call", "name": "exec", "call_id": "outer", "arguments": "{}"})
        transcript.event(timestamp, {"type": "exec_command_begin", "call_id": "inner", "command": ["bash", "-lc", "pytest tests/test_api.py"]})
        actions = transcript.activity.snapshot()
        self.assertEqual(actions["last"]["kind"], "test")
        self.assertEqual(actions["last"]["files"], ["tests/test_api.py"])
        transcript.event(timestamp, {"type": "exec_command_end", "call_id": "inner", "command": ["pytest", "tests/test_api.py"], "exit_code": 0})
        self.assertEqual(transcript.activity.snapshot()["last"]["outcome"], "exit_0")

    def test_skill_context_does_not_replace_user_goal(self):
        transcript = Transcript()
        timestamp = "2026-12-09T12:00:00Z"
        transcript.message(timestamp, "user", "Implement market import")
        transcript.message(timestamp, "user", "<skill><name>openspec-omx</name>instructions</skill>")
        self.assertEqual(transcript.task, "Implement market import")
        transcript.response(timestamp, {"type": "function_call", "name": "update_plan", "arguments": json.dumps({"plan": [{"step": "Verify retry behavior", "status": "in_progress"}]})})
        self.assertEqual(transcript.plan[0]["step"], "Verify retry behavior")
        self.assertEqual(classify("exec", 'const r = await tools.write_stdin({session_id: 1, chars: ""});')["kind"], "poll")


    def test_subagent_notifications_do_not_overwrite_assignment(self):
        transcript = Transcript()
        timestamp = "2026-12-11T07:35:11Z"
        transcript.message(timestamp, "user", "Implement task history API")
        notification = '<subagent_notification>{"agent_path":"child","status":{"completed":"Stopped. I made edits."}}</subagent_notification>'
        transcript.response(timestamp, {"type": "message", "role": "user", "content": [{"text": notification}]})
        transcript.event(timestamp, {"type": "user_message", "message": notification})
        transcript.message(timestamp, "user", "<subagent_notification>truncated")
        self.assertEqual(transcript.task, "Implement task history API")
        transcript.message(timestamp, "user", notification + "\nNow run integration tests")
        self.assertEqual(transcript.task, "Now run integration tests")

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
        groups = grouper.finish(now=12)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["agents"][0]["display_status"], "waiting")
        self.assertEqual(groups[0]["agents"][1]["display_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
