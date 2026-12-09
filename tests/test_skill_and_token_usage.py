"""Regression coverage for skill evidence and session-local token accounting."""

import json
import unittest

from monitor.skill_usage import SkillUsage
from monitor.token_usage import session_token_usage
from monitor.service import RunGrouper
from monitor.transcript import Transcript


class SkillUsageTest(unittest.TestCase):
    def test_only_confirmed_reads_and_injected_content_count(self):
        usage = SkillUsage()
        path = "/home/user/.codex/skills/python-expert/SKILL.md"
        usage.injection(f"<skills>python-expert ({path})</skills>", "1")
        usage.begin("exec_command", json.dumps({"cmd": f"ls {path}"}), "list")
        usage.complete("list", path, "2")
        usage.begin("exec_command", json.dumps({"cmd": f"cat {path}"}), "failed")
        usage.complete("failed", "Process exited with code 1\nPermission denied", "3")
        self.assertEqual(usage.snapshot(), [])

        usage.begin("exec_command", json.dumps({"cmd": f"cat {path}"}), "read")
        usage.complete("read", "Process exited with code 0\nOutput:\n---\nname: python-expert\n---\nReview implementation.", "4")
        usage.injection(
            "<skill><name>python-expert</name><path>" + path +
            "</path>Follow the Python implementation and testing instructions.</skill>", "5"
        )
        self.assertEqual(len(usage.snapshot()), 1)
        skill = usage.snapshot()[0]
        self.assertEqual(skill["name"], "python-expert")
        self.assertEqual(skill["sources"], ["read", "injected"])
        self.assertEqual(skill["first"], "4")
        self.assertEqual(skill["last"], "5")

    def test_transcript_skills_are_agent_local(self):
        first, second = Transcript(), Transcript()
        first.response("1", {"type": "function_call", "name": "exec_command",
                              "arguments": json.dumps({"cmd": "cat /skills/react/SKILL.md"}), "call_id": "a"})
        first.response("2", {"type": "function_call_output", "call_id": "a",
                              "output": "---\nname: react\n---\nBuild React components."})
        self.assertEqual(first.skill_usage.snapshot()[0]["name"], "react")
        self.assertEqual(second.skill_usage.snapshot(), [])

    def test_pending_read_is_not_used(self):
        usage = SkillUsage()
        usage.begin("exec_command", json.dumps({"cmd": "cat /skills/react/SKILL.md"}), "a")
        self.assertEqual(usage.snapshot(), [])


class SessionTokenTest(unittest.TestCase):
    def test_separate_unrelated_roots_sharing_home(self):
        home = "/tmp/project/.omx/runtime/codex-home/omx-1"

        def agent(thread, tokens, parent=None, pid=None):
            return {
                "id": thread, "parent": parent, "home": home, "cwd": "/tmp/project",
                "name": thread, "role": "agent", "status": "idle", "pid": pid,
                "start": 10, "last": 20, "tokens": {"total_tokens": tokens},
            }

        agents = {
            "current": agent("current", 100, pid=42),
            "child": agent("child", 30, parent="current"),
            "old": agent("old", 9000),
        }
        grouper = RunGrouper(agents, {42: {"env": {}}}, False)
        for item in agents.values():
            grouper.add_agent(item)
        self.assertEqual(len(grouper.groups), 2)
        current = next(group for group in grouper.groups.values() if group["root_thread_id"] == "current")
        self.assertEqual({a["id"] for a in current["agents"]}, {"current", "child"})
        self.assertEqual(session_token_usage(current["agents"])["total_tokens"], 130)
        old = next(group for group in grouper.groups.values() if group["root_thread_id"] == "old")
        self.assertEqual(session_token_usage(old["agents"])["total_tokens"], 9000)

    def test_missing_and_duplicate_threads(self):
        known = {"id": "a", "tokens": {"total_tokens": 100}}
        unknown = {"id": "b", "tokens": {}}
        usage = session_token_usage([known, known, unknown])
        self.assertEqual(usage["total_tokens"], 100)
        self.assertEqual(usage["thread_count"], 2)
        self.assertEqual(usage["coverage"]["total_tokens"], 1)
        self.assertIsNone(usage["input_tokens"])
        self.assertIsNone(session_token_usage([unknown])["total_tokens"])


if __name__ == "__main__":
    unittest.main()
