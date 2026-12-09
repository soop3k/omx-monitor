"""Lightweight Linux resource monitoring and explicit process/container controls."""

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

PROC = Path("/proc")
CLOCK_TICKS = os.sysconf("SC_CLK_TCK")
HISTORY_SIZE = 360
INTERVAL = 5


def read_text(path):
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def memory():
    values = {}
    for line in read_text(PROC / "meminfo").splitlines():
        key, _, value = line.partition(":")
        fields = value.split()
        if fields and fields[0].isdigit():
            values[key] = int(fields[0]) * 1024
    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable", values.get("MemFree", 0))
    swap_total = values.get("SwapTotal", 0)
    return {
        "total": total, "used": max(0, total - available), "available": available,
        "swap_total": swap_total, "swap_used": max(0, swap_total - values.get("SwapFree", 0)),
    }


def cpu_ticks():
    fields = read_text(PROC / "stat").splitlines()
    if not fields or not fields[0].startswith("cpu "):
        return None
    ticks = [int(value) for value in fields[0].split()[1:9]]
    return sum(ticks), sum(ticks[3:5])


def cpu_percent(previous, current):
    if not previous or not current:
        return None
    total = current[0] - previous[0]
    idle = current[1] - previous[1]
    return round(max(0, min(100, 100 * (total - idle) / total)), 1) if total > 0 else None


def process_info(path):
    """Read identity, RSS and CPU ticks without exposing command-line arguments."""
    try:
        raw = (path / "stat").read_text()
        name = raw[raw.index("(") + 1:raw.rindex(")")]
        fields = raw.rsplit(")", 1)[1].split()
        status = (path / "status").read_text()
        values = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
        uid = int(values["Uid"].split()[0])
        rss = int(values.get("VmRSS", "0").split()[0]) * 1024
        return {
            "pid": int(path.name), "name": name, "uid": uid,
            "ppid": int(fields[1]), "state": fields[0], "start": int(fields[19]),
            "ticks": int(fields[11]) + int(fields[12]), "rss": rss,
        }
    except (OSError, ValueError, IndexError, KeyError):
        return None


def protected_processes():
    """Never allow killing the monitor, its ancestors, or essential infrastructure."""
    protected = {0, 1, os.getpid()}
    pid = os.getpid()
    while pid > 1:
        row = process_info(PROC / str(pid))
        if not row or row["ppid"] in protected:
            break
        pid = row["ppid"]
        protected.add(pid)
    return protected


def can_stop_process(row, protected=None):
    protected = protected_processes() if protected is None else protected
    return (
        row["uid"] == os.getuid()
        and os.getuid() != 0
        and row["pid"] not in protected
        and row["state"] not in {"Z", "X"}
        and row["name"] not in {"sshd", "systemd", "caddy", "dockerd", "containerd", "containerd-shim", "tmux"}
    )


def processes(previous, elapsed):
    rows = []
    protected = protected_processes()
    for path in PROC.glob("[0-9]*"):
        row = process_info(path)
        if not row:
            continue
        key = (row["pid"], row["start"])
        old = previous.get(key)
        row["cpu"] = round(max(0, row["ticks"] - old) / CLOCK_TICKS / elapsed * 100, 1) if old is not None and elapsed > 0 else None
        row["can_stop"] = can_stop_process(row, protected)
        if row["uid"] == os.getuid():
            try:
                row["cwd"] = os.readlink(path / "cwd")
            except OSError:
                pass
        rows.append(row)
    ticks = {(row["pid"], row["start"]): row["ticks"] for row in rows}
    return sorted(rows, key=lambda row: row["rss"], reverse=True)[:100], ticks


def docker_command(*args, timeout=8):
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=timeout, check=True,
    ).stdout


def docker_rows(output):
    return [json.loads(line) for line in output.splitlines() if line.strip()]


def compose_project(labels):
    for label in labels.split(","):
        key, _, value = label.partition("=")
        if key == "com.docker.compose.project":
            return value
    return None


def docker_snapshot():
    try:
        running = docker_rows(docker_command("ps", "--no-trunc", "--format", "{{json .}}"))
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"available": False, "error": "Docker niedostępny dla użytkownika usługi.", "rows": [], "count": None}

    usage = {}
    warning = None
    if running:
        try:
            stats = docker_rows(docker_command("stats", "--no-stream", "--no-trunc", "--format", "{{json .}}"))
            usage = {row.get("ID") or row.get("Container"): row for row in stats}
        except (OSError, subprocess.SubprocessError, ValueError):
            warning = "Nie udało się odczytać bieżących statystyk Docker."

    rows = []
    for container in running:
        identity = container["ID"]
        stat = usage.get(identity) or next((value for key, value in usage.items() if key and identity.startswith(key)), {})
        name = container.get("Names", "")
        rows.append({
            "id": identity, "name": name, "image": container.get("Image"),
            "status": container.get("Status"), "cpu": stat.get("CPUPerc"),
            "memory": stat.get("MemUsage"), "memory_percent": stat.get("MemPerc"),
            "pids": stat.get("PIDs"),
            "project": compose_project(container.get("Labels", "")),
            "can_stop": True,
        })
    return {"available": True, "count": len(rows), "rows": rows, "error": warning}


def stop_process(pid, start, force=False):
    if type(pid) is not int or type(start) is not int or pid <= 1:
        raise ValueError("Invalid process identity")
    row = process_info(PROC / str(pid))
    if not row or row["start"] != start:
        raise ValueError("Proces zakończył się lub PID został ponownie użyty.")
    if not can_stop_process(row):
        raise ValueError("Proces chroniony lub należy do innego użytkownika.")

    # A pidfd avoids signalling another process if the PID changes between checks.
    if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        raise ValueError("Kernel/Python does not support safe process signalling.")
    fd = os.pidfd_open(pid)
    try:
        current = process_info(PROC / str(pid))
        if not current or current["start"] != start or not can_stop_process(current):
            raise ValueError("Process identity changed")
        signal.pidfd_send_signal(fd, signal.SIGKILL if force else signal.SIGTERM)
    finally:
        os.close(fd)
    return {"ok": True, "message": "Wysłano SIGKILL." if force else "Wysłano SIGTERM."}


def valid_container_id(identity):
    return isinstance(identity, str) and len(identity) == 64 and all(c in "0123456789abcdef" for c in identity)


def stop_container(identity, force=False):
    if not valid_container_id(identity):
        raise ValueError("Invalid Docker container ID")
    rows = docker_rows(docker_command("ps", "--no-trunc", "--format", "{{json .}}"))
    if not any(row["ID"] == identity for row in rows):
        raise ValueError("Kontener nie jest już uruchomiony.")
    if force:
        docker_command("kill", identity, timeout=15)
    else:
        docker_command("stop", "--time", "10", identity, timeout=25)
    return {"ok": True, "message": "Kontener zatrzymany."}


def running_project_ids(project):
    rows = docker_rows(docker_command("ps", "--no-trunc", "--format", "{{json .}}"))
    return {
        row["ID"] for row in rows
        if compose_project(row.get("Labels", "")) == project
    }


def stop_project(project, identities, force=False):
    """Stop only the exact Compose group confirmed by the operator."""
    if not isinstance(project, str) or not project or len(project) > 256:
        raise ValueError("Invalid Compose project")
    if not isinstance(identities, list) or not identities or len(identities) > 400:
        raise ValueError("Invalid container list")
    if not all(valid_container_id(identity) for identity in identities):
        raise ValueError("Invalid Docker container ID")

    expected = set(identities)
    if len(expected) != len(identities):
        raise ValueError("Duplicate Docker container IDs")
    if running_project_ids(project) != expected:
        raise ValueError("Skład grupy się zmienił. Odśwież widok i potwierdź ponownie.")

    try:
        if force:
            docker_command("kill", *sorted(expected), timeout=30)
        else:
            docker_command("stop", "--time", "10", *sorted(expected), timeout=60)
    except (OSError, subprocess.SubprocessError):
        # A partial failure is possible; verify actual state before reporting.
        pass

    remaining = running_project_ids(project)
    stopped = len(expected - remaining)
    return {
        "ok": not remaining,
        "message": f"Zatrzymane: {stopped}/{len(expected)}. Nadal uruchomione w projekcie: {len(remaining)}.",
        "remaining": len(remaining),
    }


class VPSMonitor:
    """One bounded sampler for all clients; Docker work never blocks host sampling."""

    def __init__(self):
        self.lock = threading.Lock()
        self.history = deque(maxlen=HISTORY_SIZE)
        self.snapshot = None
        self.docker = {"available": False, "count": None, "rows": [], "error": "Oczekiwanie na Docker…"}
        self.previous_cpu = None
        self.previous_processes = {}
        self.previous_time = time.monotonic()

    def sample(self):
        now = time.monotonic()
        mem = memory()
        ticks = cpu_ticks()
        cpu = cpu_percent(self.previous_cpu, ticks)
        rows, process_ticks = processes(self.previous_processes, now - self.previous_time)
        self.previous_cpu = ticks
        self.previous_processes = process_ticks
        self.previous_time = now
        disk = shutil.disk_usage("/")
        loads = os.getloadavg()
        pressure = {}
        for resource in ("cpu", "memory", "io"):
            pressure[resource] = read_text(PROC / "pressure" / resource).strip()
        vmstat = dict(line.split() for line in read_text(PROC / "vmstat").splitlines() if len(line.split()) == 2)
        sample = {
            "oom_kills": int(vmstat["oom_kill"]) if "oom_kill" in vmstat else None,
            "time": time.time(), "cpu": cpu, "cores": os.cpu_count(),
            "memory": mem, "disk": {"total": disk.total, "used": disk.used, "free": disk.free},
            "load": loads, "uptime": float(read_text(PROC / "uptime").split()[0]),
            "processes": rows, "pressure": pressure,
        }
        with self.lock:
            self.history.append({"time": sample["time"], "cpu": cpu,
                                 "memory": round(mem["used"] / mem["total"] * 100, 1) if mem["total"] else None,
                                 "swap": mem["swap_used"]})
            self.snapshot = sample

    def host_loop(self):
        while True:
            try:
                self.sample()
            except (OSError, ValueError, IndexError):
                pass
            time.sleep(INTERVAL)

    def docker_loop(self):
        while True:
            try:
                result = docker_snapshot()
                with self.lock:
                    self.docker = result
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pass
            time.sleep(10)

    def start(self):
        self.sample()
        threading.Thread(target=self.host_loop, daemon=True, name="vps-host").start()
        threading.Thread(target=self.docker_loop, daemon=True, name="vps-docker").start()

    def get(self):
        with self.lock:
            return {**(self.snapshot or {}), "docker": self.docker, "history": list(self.history)}

    def action(self, data):
        force = data.get("force", False)
        if type(force) is not bool:
            raise ValueError("Invalid force flag")
        if data.get("kind") == "process":
            return stop_process(data.get("pid"), data.get("start"), force)
        if data.get("kind") == "container":
            return stop_container(data.get("id"), force)
        if data.get("kind") == "docker_project":
            return stop_project(data.get("project"), data.get("ids"), force)
        raise ValueError("Unknown resource type")
