"""Discover OMX processes, isolated Codex homes and team workers."""

import os
import re
from pathlib import Path

from .common import read_json, redact, shorten, text

SKIP = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", "target", "dist",
    "build", ".cache", "vendor", "plugins", "skills", "prompts", "logs", "tmp",
    "cache", ".npm",
}
ENV_KEYS = {b"CODEX_HOME", b"OMX_SESSION_ID", b"OMX_TEAM_WORKER", b"OMX_TEAM_LEADER_CWD", b"OMX_TEAM_STATE_ROOT", b"OMX_STATE_ROOT", b"TMUX_PANE", b"TMUX"}


def runtime_key(home):
    match = re.search(r"(/\.omx/runtime/codex-home/[^/]+)", home)
    return "runtime:" + home[:match.end()] if match else None


def process_environment(proc):
    try:
        fields = (proc / "environ").read_bytes().split(b"\0")
        return {
            key.decode(): value.decode(errors="replace")
            for key, _, value in (field.partition(b"=") for field in fields)
            if key in ENV_KEYS
        }
    except OSError:
        return {}


def open_rollouts(proc):
    try:
        for fd in (proc / "fd").iterdir():
            try:
                target = os.readlink(fd)
                if "/rollout-" in target and target.endswith(".jsonl"):
                    yield str(Path(target).resolve())
            except OSError:
                continue
    except OSError:
        return


def process_scan():
    processes, openfiles, omx = {}, {}, []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            argv = [
                part.decode(errors="replace")
                for part in (proc / "cmdline").read_bytes().split(b"\0") if part
            ]
            if not argv:
                continue
            pid = int(proc.name)
            parent = int((proc / "stat").read_text().rsplit(")", 1)[1].split()[1])
            info = processes[pid] = {"parent": parent, "pid": pid}
            is_omx = any(
                re.search(r"(^|/)(omx|oh-my-codex)(/|$|\.js$)", arg)
                for arg in argv[:4]
            )
            is_codex = any(
                re.search(r"(^|/)(codex|codex\.js|codex-[^/]+)$", arg)
                for arg in argv[:4]
            )
            if not (is_omx or is_codex):
                continue
            cwd = os.readlink(proc / "cwd")
            env = process_environment(proc)
            home = Path(env.get("CODEX_HOME", str(Path.home() / ".codex")))
            if not home.is_absolute():
                home = Path(cwd) / home
            info.update(cwd=cwd, home=str(home.resolve()), env=env,
                        omx=is_omx, codex=is_codex)
            if is_omx:
                omx.append(info)
            if is_codex:
                for path in open_rollouts(proc):
                    openfiles[path] = pid
        except (OSError, ValueError, IndexError):
            continue

    for process in processes.values():
        if not (process.get("codex") or process.get("omx")):
            continue
        seen = set()
        parent = process["parent"]
        while parent in processes and parent not in seen:
            seen.add(parent)
            ancestor = processes[parent]
            if ancestor.get("omx"):
                process["omx_parent"] = parent
            parent = ancestor["parent"]
    return processes, openfiles, omx


def discover(config, processes):
    homes = {Path.home() / ".codex"}
    states, warnings = set(), []
    if os.getenv("CODEX_HOME"):
        homes.add(Path(os.environ["CODEX_HOME"]).expanduser())
    homes.update(Path(path).expanduser() for path in config.codex_home)
    homes.update(Path(p["home"]) for p in processes.values() if "home" in p)
    for root in config.root:
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            warnings.append(f"Nie istnieje katalog: {root}")
            continue
        for base, dirs, _ in os.walk(root, followlinks=False):
            path = Path(base)
            dirs[:] = [
                d for d in dirs if d not in SKIP
                and (not d.startswith(".") or d in {".omx", ".codex"})
            ]
            if "sessions" in dirs and (
                path.name == ".codex" or "codex-home" in path.parts
                or (path / "config.toml").exists()
            ):
                homes.add(path)
                dirs[:] = [d for d in dirs if d not in {"sessions", "archived_sessions"}]
            if path.name == ".omx" and "state" in dirs:
                states.add(path / "state")
            if path.name == "state" and "team" in dirs and ".omx" in path.parts:
                states.add(path)
            if path.name == "worktrees" and "codex-home" in path.parts:
                dirs.clear()
    return {path.resolve() for path in homes if path.is_dir()}, states, warnings


def team_workers(states):
    workers = []
    for state in states:
        for team in (state / "team").glob("*"):
            if not team.is_dir():
                continue
            config = {**read_json(team / "manifest.json"), **read_json(team / "manifest.v2.json"), **read_json(team / "config.json")}
            leader_cwd = config.get("leader_cwd") or config.get("cwd") or str(state.parent.parent)
            for worker in (team / "workers").glob("*"):
                if not worker.is_dir():
                    continue
                meta = {
                    **read_json(worker / "identity.json"),
                    **read_json(worker / "status.json"),
                }
                try:
                    inbox = (worker / "inbox.md").read_text(errors="replace")
                except OSError:
                    inbox = ""
                task_id = meta.get("current_task_id") or meta.get("task_id")
                task = read_json(team / "tasks" / f"task-{task_id}.json") if task_id else {}
                workers.append({
                    "name": worker.name, "team": team.name, "state": str(state),
                    "cwd": leader_cwd,
                    "id": meta.get("session_id") or meta.get("codex_session_id") or meta.get("thread_id"),
                    "pane": meta.get("pane_id") or meta.get("tmux_pane_id"),
                    "status": meta.get("state") or meta.get("status") or "unknown",
                    "role": meta.get("role"),
                    "task": shorten(redact(text(task.get("description") or task.get("subject") or inbox)), 320),
                    "worker_cwd": meta.get("cwd") or meta.get("worktree_path"),
                    "team_session": config.get("leader_session_id") or config.get("omx_session_id") or config.get("session_id"),
                })
    return workers
