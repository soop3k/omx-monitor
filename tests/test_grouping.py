"""Regression coverage for team and nested process grouping."""

import unittest

from monitor.service import RunGrouper


def agent(identity, pid, home, cwd="/work/project", **extra):
    return {
        "id": identity, "name": identity, "parent": None, "pid": pid,
        "home": home, "cwd": cwd, "status": "idle", "last": 100,
        "start": 10, "path": "/tmp/" + identity, **extra,
    }


def process(pid, home, session=None, worker=False, **extra):
    env = {"OMX_SESSION_ID": session} if session else {}
    if worker:
        env.update(OMX_TEAM_WORKER="team/worker-1", OMX_TEAM_LEADER_CWD="/work/project")
    return {"pid": pid, "codex": True, "home": home, "cwd": "/work/project", "env": env, **extra}


class GroupingTest(unittest.TestCase):
    def group(self, agents, processes, omx=()):
        grouper = RunGrouper({item["id"]: item for item in agents}, processes, False)
        for item in agents:
            grouper.add_agent(item)
        grouper.add_live_processes(omx)
        return grouper.finish(now=101)

    def test_team_worker_has_separate_home_but_same_session(self):
        leader = agent("leader", 10, "/home/user/.codex")
        worker = agent("worker", 20, "/work/project/.omx/runtime/codex-home/worker")
        child = agent("child", None, worker["home"], parent="worker")
        processes = {
            10: process(10, leader["home"], "session-a", omx_parent=1),
            20: process(20, worker["home"], "session-a", worker=True),
        }
        groups = self.group([worker, child, leader], processes)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["id"], "pid:1")
        self.assertEqual({item["id"] for item in groups[0]["agents"]}, {"leader", "worker", "child"})

    def test_manifest_owner_overrides_worker_runtime(self):
        leader = agent("leader", 10, "/home/user/.codex")
        worker = agent("worker", 20, "/work/project/.omx/runtime/codex-home/worker",
                       team="team-a", team_state="/work/project/.omx/state", team_session="leader")
        processes = {
            10: process(10, leader["home"], omx_parent=1),
            20: process(20, worker["home"], omx_parent=2),
        }
        launcher = process(2, worker["home"], codex=False, omx=True)
        processes[2] = launcher
        groups = self.group([worker, leader], processes, [launcher])
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["agents"]), 2)

    def test_independent_sessions_in_same_workspace_remain_separate(self):
        first = agent("first", 10, "/home/user/.codex")
        second = agent("second", 20, "/home/user/.codex")
        worker = agent("worker", 30, "/work/project/.omx/runtime/codex-home/worker")
        processes = {
            10: process(10, first["home"], "session-a", omx_parent=1),
            20: process(20, second["home"], "session-b", omx_parent=2),
            30: process(30, worker["home"], "session-b", worker=True),
        }
        groups = self.group([worker, first, second], processes)
        self.assertEqual(len(groups), 2)
        memberships = {group["id"]: {item["id"] for item in group["agents"]} for group in groups}
        self.assertEqual(memberships, {"pid:1": {"first"}, "pid:2": {"second", "worker"}})

    def test_nested_omx_process_does_not_create_new_session(self):
        leader = agent("leader", 10, "/home/user/.codex")
        launcher = process(1, leader["home"], codex=False, omx=True)
        helper = process(2, leader["home"], codex=False, omx=True, omx_parent=1)
        groups = self.group([leader], {10: process(10, leader["home"], omx_parent=1), 1: launcher, 2: helper}, [launcher, helper])
        self.assertEqual(len(groups), 1)
        self.assertIn(2, groups[0]["pids"])


if __name__ == "__main__":
    unittest.main()
