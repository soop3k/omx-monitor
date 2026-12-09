"""Tests for VPS metrics and guarded control actions."""

import json
import os
import signal
import unittest
from unittest.mock import patch

from monitor.vps import (
    VPSMonitor, can_stop_process, compose_project, cpu_percent, docker_snapshot,
    stop_container, stop_process, stop_project,
)


class VPSMonitorTest(unittest.TestCase):
    def test_cpu_delta(self):
        self.assertIsNone(cpu_percent(None, (100, 50)))
        self.assertEqual(cpu_percent((100, 50), (200, 75)), 75)
        self.assertIsNone(cpu_percent((100, 50), (100, 50)))

    def test_docker_count_and_compose_project(self):
        identity = "a" * 64
        listing = json.dumps({
            "ID": identity, "Names": "backend", "Image": "test",
            "Labels": "foo=bar,com.docker.compose.project=example",
            "Status": "Up",
        })
        stats = json.dumps({
            "ID": identity, "MemUsage": "100MiB / 1GiB",
            "CPUPerc": "5%", "MemPerc": "10%", "PIDs": "3",
        })
        with patch("monitor.vps.docker_command", side_effect=[listing, stats]):
            data = docker_snapshot()
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["rows"][0]["project"], "example")
        self.assertEqual(data["rows"][0]["memory"], "100MiB / 1GiB")
        self.assertIsNone(compose_project("other=value"))

    def test_docker_permission_denied(self):
        with patch("monitor.vps.docker_command", side_effect=PermissionError):
            data = docker_snapshot()
        self.assertFalse(data["available"])
        self.assertIsNone(data["count"])

    def test_container_requires_exact_running_id(self):
        identity = "b" * 64
        with patch("monitor.vps.docker_command", return_value="") as docker:
            with self.assertRaises(ValueError):
                stop_container(identity)
            docker.assert_called_once()
        with patch("monitor.vps.docker_command", side_effect=[json.dumps({"ID": identity}), ""]) as docker:
            stop_container(identity, force=True)
            docker.assert_called_with("kill", identity, timeout=15)

    def test_stop_project_targets_only_confirmed_containers(self):
        identities = ["a" * 64, "b" * 64]
        rows = [json.dumps({"ID": value, "Labels": "com.docker.compose.project=trade"}) for value in identities]
        other = json.dumps({"ID": "c" * 64, "Labels": "com.docker.compose.project=other"})
        with patch("monitor.vps.docker_command", side_effect=["\n".join(rows + [other]), "", other]) as docker:
            result = stop_project("trade", identities)
            self.assertTrue(result["ok"])
            self.assertEqual(result["remaining"], 0)
            docker.assert_any_call("stop", "--time", "10", *identities, timeout=60)

    def test_stop_project_rejects_changed_membership(self):
        identity = "a" * 64
        listing = json.dumps({"ID": identity, "Labels": "com.docker.compose.project=trade"})
        with patch("monitor.vps.docker_command", return_value=listing) as docker:
            with self.assertRaises(ValueError):
                stop_project("trade", [identity, "b" * 64], force=True)
            docker.assert_called_once()

    def test_kill_project_reports_remaining_containers(self):
        identity = "a" * 64
        listing = json.dumps({"ID": identity, "Labels": "com.docker.compose.project=trade"})
        with patch("monitor.vps.docker_command", side_effect=[listing, "", listing]) as docker:
            result = stop_project("trade", [identity], force=True)
            self.assertFalse(result["ok"])
            self.assertEqual(result["remaining"], 1)
            docker.assert_any_call("kill", identity, timeout=30)

    def test_process_identity_and_protection(self):
        row = {"pid": 42, "uid": 1000, "name": "python", "state": "S", "start": 10}
        with patch("monitor.vps.os.getuid", return_value=1000):
            self.assertTrue(can_stop_process(row, {1, 2}))
            self.assertFalse(can_stop_process(row, {42}))
            self.assertFalse(can_stop_process({**row, "uid": 0}, set()))
            self.assertFalse(can_stop_process({**row, "name": "sshd"}, set()))
        with patch("monitor.vps.process_info", return_value=row):
            with self.assertRaises(ValueError):
                stop_process(42, 11)
        with patch("monitor.vps.process_info", return_value=row), \
                patch("monitor.vps.can_stop_process", return_value=True), \
                patch("monitor.vps.os.pidfd_open", return_value=123), \
                patch("monitor.vps.os.close") as close, \
                patch("monitor.vps.signal.pidfd_send_signal") as send:
            stop_process(42, 10, True)
            send.assert_called_once_with(123, signal.SIGKILL)
            close.assert_called_once_with(123)

    def test_action_rejects_non_boolean_force(self):
        with self.assertRaises(ValueError):
            VPSMonitor().action({"kind": "process", "force": "true"})


if __name__ == "__main__":
    unittest.main()
