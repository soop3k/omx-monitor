"""Build session snapshots and resolve agents to recorded transcripts."""

import threading
import time
from pathlib import Path

from .discovery import discover, process_scan, runtime_key, team_workers
from .common import parse_time
from .transcript import TranscriptReader
from .brief import Briefs
from .cost import agent_cost, session_cost
from .token_usage import recent_token_usage, session_token_usage, uncached_input, uncached_total
from .reply import ReplyError, reply_reason, send_reply, validate_message


def collect_agents(homes, processes, openfiles, reader, days, now):
    agents, paths = {}, set()
    for home in sorted(homes):
        for file in (home / "sessions").rglob("rollout-*.jsonl"):
            try:
                path = str(file.resolve())
                if now - file.stat().st_mtime > days * 86400 and path not in openfiles:
                    continue
                paths.add(path)
                record = reader.read(path)
                if record is None:
                    continue
                agent = dict(record, home=str(home), pid=openfiles.get(path), pane=None)
                if agent["pid"]:
                    agent["pane"] = processes.get(agent["pid"], {}).get("env", {}).get("TMUX_PANE")
                old = agents.get(agent["id"])
                if old is None or (bool(agent["pid"]), agent["last"]) > (bool(old["pid"]), old["last"] or 0):
                    agents[agent["id"]] = agent
            except OSError:
                continue
    reader.prune(paths)
    return agents


def match_workers(agents, workers):
    for worker in workers:
        agent = agents.get(str(worker["id"])) if worker["id"] else None
        if not agent and worker["pane"]:
            matches = [
                candidate for candidate in agents.values()
                if candidate["pane"] == worker["pane"] and candidate["pid"]
            ]
            if len(matches) == 1:
                agent = matches[0]
        if not agent and worker["worker_cwd"]:
            matches = [
                candidate for candidate in agents.values()
                if candidate["cwd"] == worker["worker_cwd"] and candidate["pid"]
            ]
            if len(matches) == 1:
                agent = matches[0]
        if agent:
            agent.update(
                name=worker["name"], team=worker["team"],
                team_state=worker["state"], team_status=worker["status"],
                task=worker["task"] or agent["task"],
                role=worker["role"] or agent["role"],
                team_session=worker["team_session"], pane=worker["pane"] or agent["pane"],
            )
            worker["matched"] = True


def link_delegations(agents):
    """Connect explicit spawn results when session metadata lacks a parent."""
    for parent in list(agents.values()):
        children = parent.get("progress", {}).get("activity", {}).get("children", [])
        for child in children:
            child_id = child["id"]
            if child_id == parent["id"]:
                continue
            if child_id in agents:
                agent = agents[child_id]
                if not agent.get("parent"):
                    agent["parent"] = parent["id"]
                if agent["parent"] == parent["id"]:
                    agent["delegated_task"] = child["task"]
                continue
            agents[child_id] = {
                "id": child_id, "parent": parent["id"], "name": child["role"] or "Subagent",
                "role": child["role"] or "subagent", "home": parent["home"], "cwd": parent["cwd"],
                "task": child["task"], "delegated_task": child["task"],
                "summary": "Delegacja zapisana; brak osobnego transkryptu.",
                "status": "unknown", "last": parse_time(child.get("time")), "start": parse_time(child.get("time")), "tokens": {},
                "pid": None, "pane": None, "path": None,
            }


ACTIVE_STATES = {"working", "running", "busy", "draining", "waiting"}
STALE_AFTER_SECONDS = 180


def resolve_agent_status(agent, run_active, now):
    """Distinguish recent work from an old, possibly interrupted transcript."""
    status = agent.get("team_status") or agent.get("status", "unknown")
    source = "team state" if agent.get("team_status") else "last transcript event"
    last = agent.get("last")

    if status in {"done", "completed", "failed", "error", "interrupted"}:
        return status, source
    if not run_active and not agent.get("pid"):
        return "offline", "no live process matched"

    if status in ACTIVE_STATES:
        if not last or now - last > STALE_AFTER_SECONDS:
            return "stale", "no recorded activity in the last 3 minutes; live work unconfirmed"
        current = agent.get("progress", {}).get("activity", {}).get("current", [])
        if any(action.get("kind") == "wait" for action in current):
            return "waiting", "recent recorded wait tool call"
        return status, source + " (recent activity, not a heartbeat)"

    if status == "idle" and not agent.get("pid"):
        if not last or now - last > STALE_AFTER_SECONDS:
            return "stale", "historical idle state; no current worker process confirmed"
    return status, source


def live_agent(agent, group, agents, now):
    """Only show current work, not a recently read historical child transcript."""
    if not group["active"]:
        return False
    status = agent.get("display_status")
    if status not in {"working", "running", "busy", "draining", "unknown"}:
        return False
    last = agent.get("last") or 0
    start = agent.get("start") or 0
    if status == "unknown":
        if not start or not 0 <= now - start <= 120:
            return False
    elif not last or not 0 <= now - last <= STALE_AFTER_SECONDS:
        return False
    if agent.get("pid"):
        return True
    # Native children can share the leader process. Require an explicit
    # parent chain inside this session and evidence from its current turn.
    seen = {agent["id"]}
    current = agent
    while current.get("parent"):
        parent_id = current["parent"]
        if parent_id in seen or parent_id not in agents:
            return False
        seen.add(parent_id)
        parent = agents[parent_id]
        if parent.get("display_status") in {"done", "completed", "failed", "error", "interrupted", "offline"}:
            return False
        turn_start = parent.get("turn_start")
        if turn_start and max(last, start) < turn_start:
            return False
        if parent.get("pid"):
            return True
        current = parent
    return False


def reply_target(agent, agents):
    """Native subagents share their parent's terminal; never paste into a guessed pane."""
    current = agent
    seen = {agent["id"]}
    while current.get("parent"):
        parent = current["parent"]
        if parent in seen or parent not in agents:
            return None, "Nie odnaleziono jednoznacznego Orchestratora."
        seen.add(parent)
        current = agents[parent]
    reason = reply_reason(current)
    if reason:
        return None, reason
    roots = [
        item for item in agents.values()
        if item.get("pid") == current.get("pid") and not item.get("parent")
    ]
    if len(roots) != 1:
        return None, "Nie można jednoznacznie ustalić aktywnego wątku Codexa."
    return current, None


class RunGrouper:
    def __init__(self, agents, processes, include_codex):
        self.agents = agents
        self.processes = processes
        self.include_codex = include_codex
        self.groups = {}
        self.process_groups = {}
        self.session_roots = {}
        self.identities = {}

    def root_agent(self, agent):
        seen = set()
        while agent.get("parent") in self.agents and agent["id"] not in seen:
            seen.add(agent["id"])
            agent = self.agents[agent["parent"]]
        return agent

    def omx_pid(self, agent):
        return self.processes.get(agent.get("pid"), {}).get("omx_parent")

    def group(self, key, title, cwd, home):
        return self.groups.setdefault(key, {
            "id": key, "title": title, "cwd": cwd, "home": home,
            "agents": [], "pids": [], "evidence": [],
        })

    @staticmethod
    def mark(group, evidence, pid=None):
        if evidence not in group["evidence"]:
            group["evidence"].append(evidence)
        if pid and pid not in group["pids"]:
            group["pids"].append(pid)

    def process_owner(self, pid):
        """Resolve a worker to a unique leader; never merge independent runs by cwd alone."""
        process = self.processes.get(pid, {})
        env = process.get("env", {})
        session = env.get("OMX_SESSION_ID")
        leader_cwd = env.get("OMX_TEAM_LEADER_CWD")
        if not env.get("OMX_TEAM_WORKER"):
            return None
        leaders = [item for item in self.agents.values() if item.get("pid") and not item.get("parent") and not item.get("team")
                   and not self.processes.get(item["pid"], {}).get("env", {}).get("OMX_TEAM_WORKER")]
        if session:
            exact = [item for item in leaders if self.processes.get(item["pid"], {}).get("env", {}).get("OMX_SESSION_ID") == session]
            if exact:
                return exact[0] if len(exact) == 1 else None
            # A different explicit session ID is not a match by workspace alone.
            leaders = [item for item in leaders if not self.processes.get(item["pid"], {}).get("env", {}).get("OMX_SESSION_ID")]
        if leader_cwd:
            exact = [item for item in leaders if item.get("cwd") == leader_cwd]
            return exact[0] if len(exact) == 1 else None
        return None

    def team_owner(self, agent):
        session = agent.get("team_session")
        if session:
            exact = [item for item in self.agents.values() if not item.get("parent") and item.get("id") != agent.get("id")
                     and (item["id"] == str(session) or (item.get("pid") and self.processes.get(item["pid"], {}).get("env", {}).get("OMX_SESSION_ID") == session))
                     and not item.get("team") and not self.processes.get(item.get("pid"), {}).get("env", {}).get("OMX_TEAM_WORKER")]
            if len(exact) == 1:
                return exact[0]
        return self.process_owner(agent.get("pid"))

    def identity(self, agent):
        root = self.root_agent(agent)
        linked_root = self.team_owner(root) or self.team_owner(agent)
        if linked_root:
            root = self.root_agent(linked_root)
        key = runtime_key(root["home"])
        pid = self.omx_pid(root)
        if not linked_root:
            key = key or runtime_key(agent["home"])
            pid = pid or self.omx_pid(agent)
        title = Path(root["cwd"]).name or Path(root["home"]).name or "OMX"
        if key:
            evidence = "isolated OMX CODEX_HOME"
        elif pid:
            key, evidence = f"pid:{pid}", "OMX process ancestry"
        elif agent.get("team"):
            key = f"team:{agent['team_state']}:{agent['team']}"
            title, evidence = agent["team"], "OMX team state"
        elif self.include_codex:
            key, evidence = f"thread:{root['id']}", "Codex (not verified OMX)"
        else:
            return
        return key, root, linked_root, pid, title, evidence

    def prepare_sessions(self):
        """One Codex home may contain multiple unrelated root conversations."""
        for agent in self.agents.values():
            identity = self.identity(agent)
            if identity is None:
                continue
            self.identities[agent["id"]] = identity
            key, root, *_ = identity
            self.session_roots.setdefault(key, set()).add(root["id"])

    def add_agent(self, agent):
        if not self.identities:
            self.prepare_sessions()
        identity = self.identities.get(agent["id"])
        if identity is None:
            return
        base, root, linked_root, pid, title, evidence = identity
        # Preserve the old ID for a unique root; split when the home/PID
        # contains independent threads. Explicit parent/team links still group.
        key = base
        if len(self.session_roots[base]) > 1:
            key = f"{base}:thread:{root['id']}"
        group = self.group(key, title, root["cwd"], root["home"])
        group["root_thread_id"] = root["id"]
        group["agents"].append(agent)
        self.mark(group, evidence, pid)
        for process_id in (agent.get("pid"), root.get("pid")):
            if process_id:
                self.process_groups[process_id] = key
        if linked_root:
            self.mark(group, "team leader ownership")
            worker_launcher = self.omx_pid(agent)
            if worker_launcher and worker_launcher != pid:
                self.process_groups.setdefault(worker_launcher, key)

    def add_live_processes(self, omx):
        for process in omx:
            pid = process["pid"]
            owner = self.process_owner(pid)
            owner_key = self.process_groups.get(owner["pid"]) if owner else None
            mapped = self.process_groups.get(pid) or owner_key
            if mapped in self.groups:
                self.mark(self.groups[mapped], "live team/OMX process", pid)
                continue
            outer = process.get("omx_parent")
            if outer:
                outer_groups = [group for group in self.groups.values() if outer in group["pids"]]
                if len(outer_groups) == 1:
                    self.mark(outer_groups[0], "nested OMX process", pid)
                    continue
            linked = any(
                pid in group["pids"] or any(
                    child.get("omx_parent") == pid and self.process_groups.get(child["pid"]) == group["id"]
                    for child in self.processes.values() if child.get("codex")
                )
                for group in self.groups.values()
            )
            if linked:
                continue
            base = runtime_key(process["home"]) or f"pid:{pid}"
            key = f"{base}:unmapped:{pid}" if base in self.session_roots else base
            group = self.group(key, Path(process["cwd"]).name or "OMX", process["cwd"], process["home"])
            self.mark(group, "live OMX process", pid)

        for process in self.processes.values():
            if not process.get("codex"):
                continue
            owner = self.process_owner(process["pid"])
            mapped = self.process_groups.get(process["pid"]) or (self.process_groups.get(owner["pid"]) if owner else None)
            if mapped in self.groups:
                self.mark(self.groups[mapped], "live Codex process", process["pid"])
                continue
            base = runtime_key(process["home"])
            if base:
                key = f"{base}:unmapped:{process['pid']}" if base in self.session_roots else base
                group = self.group(
                    key, Path(process["cwd"]).name or Path(process["home"]).name,
                    process["cwd"], process["home"],
                )
                self.mark(group, "live Codex in OMX home", process["pid"])

    def add_unmapped_worker(self, worker):
        owner = self.team_owner({"team_session": worker.get("team_session")})
        owner_key = self.process_groups.get(owner.get("pid")) if owner else None
        possible = [self.groups[owner_key]] if owner_key in self.groups else [
            group for group in self.groups.values()
            if group["cwd"] == worker["cwd"] and group["pids"]
        ]
        if len(possible) == 1:
            group = possible[0]
        else:
            group = self.group(
                f"team:{worker['state']}:{worker['team']}",
                worker["team"], worker["cwd"], "",
            )
        self.mark(group, "OMX team state")
        group["agents"].append({
            "id": f"worker:{worker['state']}:{worker['team']}:{worker['name']}",
            "name": worker["name"], "role": worker["role"] or "worker",
            "team": worker["team"], "team_status": worker["status"],
            "task": worker["task"], "summary": "Brak jednoznacznego powiązania z logiem Codex.",
            "tokens": {}, "status": "unknown", "pane": worker["pane"],
            "start": None, "last": None, "path": None,
            "cwd": worker["worker_cwd"] or worker["cwd"], "parent": None, "pid": None,
        })

    def finish(self, now=None):
        now = time.time() if now is None else now
        for group in self.groups.values():
            group["active"] = bool(group["pids"] or any(agent.get("pid") for agent in group["agents"]))
            group["last"] = max((agent.get("last") or 0 for agent in group["agents"]), default=0)
            group["token_usage"] = session_token_usage(group["agents"])
            for agent in group["agents"]:
                status, source = resolve_agent_status(agent, group["active"], now)
                agent.update(display_status=status, status_source=source)
                target, reason = reply_target(agent, self.agents) if agent["id"] in self.agents else (None, reply_reason(agent))
                agent["reply_reason"] = reason
                agent["reply_via"] = target["name"] if target and target["id"] != agent["id"] else None
            members = {agent["id"]: agent for agent in group["agents"]}
            for agent in group["agents"]:
                agent["live_view"] = live_agent(agent, group, members, now)
                agent["token_activity"] = recent_token_usage(agent.get("token_intervals", []), now)
                agent["uncached_tokens"] = uncached_total(agent.get("tokens", {}))
                agent["uncached_input_tokens"] = uncached_input(agent.get("tokens", {}))
                agent["cost"] = agent_cost(agent, now)
            group["cost"] = session_cost(group["agents"])
            group["agents"].sort(key=lambda agent: (
                bool(agent.get("parent")), agent.get("start") or 0, agent["name"],
            ))
        return sorted(self.groups.values(), key=lambda group: (group["active"], group["last"]), reverse=True)


class Monitor:
    def __init__(self, config):
        self.config = config
        self.reader = TranscriptReader()
        self.briefs = Briefs()
        self.lock = threading.RLock()
        self.snapshot = None
        self.scanned_at = 0

    def scan(self, force=False):
        with self.lock:
            now = time.time()
            if self.snapshot and not force and now - self.scanned_at < 3:
                return self.snapshot
            processes, openfiles, omx = process_scan()
            homes, states, warnings = discover(self.config, processes)
            agents = collect_agents(homes, processes, openfiles, self.reader, self.config.days, now)
            link_delegations(agents)
            workers = team_workers(states)
            match_workers(agents, workers)
            grouper = RunGrouper(agents, processes, self.config.include_codex)
            for agent in agents.values():
                grouper.add_agent(agent)
            grouper.add_live_processes(omx)
            for worker in workers:
                if not worker.get("matched"):
                    grouper.add_unmapped_worker(worker)
            self.snapshot = {
                "runs": [group for group in grouper.finish(now) if group["active"]], "now": now,
                "homes": sorted(map(str, homes)), "warnings": warnings, "days": self.config.days,
            }
            self.briefs.enrich(self.snapshot["runs"])
            self.snapshot["summary_mode"] = "ai" if self.briefs.config else "local"
            self.snapshot["summary_error"] = self.briefs.error
            self.scanned_at = time.time()
            return self.snapshot

    def reply(self, agent_id, message):
        with self.lock:
            message = validate_message(message)
            runs = [run for run in self.scan(force=True)["runs"] if run["active"]]
            matching = [(run, agent) for run in runs for agent in run["agents"] if agent["id"] == agent_id]
            if len(matching) != 1:
                raise ReplyError("Nie można jednoznacznie odnaleźć aktywnej sesji agenta.")
            run, agent = matching[0]
            all_agents = {item["id"]: item for session in runs for item in session["agents"]}
            target, reason = reply_target(agent, all_agents)
            if reason:
                raise ReplyError(reason)
            if target not in run["agents"]:
                raise ReplyError("Orchestrator nie należy do wybranej sesji.")
            if target["id"] != agent["id"]:
                message = (
                    f"Przekaż następującą wiadomość do subagenta {agent['name']} "
                    f"(thread ID: {agent['id']}), jeśli nadal jest dostępny: {message}"
                )
                result = send_reply(target, message)
                return {**result, "message": "Instrukcja przekazana do terminala Orchestratora. "
                        "Dostarczenie do subagenta zależy od Orchestratora."}
            return send_reply(target, message)

    def details(self, agent_id, offset=0, limit=100, tail=False):
        with self.lock:
            agent = next(
                (agent for run in self.scan()["runs"] for agent in run["agents"] if agent["id"] == agent_id),
                None,
            )
            if agent is None:
                raise LookupError("Agent not found")
            if not agent.get("path"):
                return {"entries": [], "message": "Brak powiązanego transkryptu.", "total": 0}
            record = self.reader.read(agent["path"], detail=True)
            if not record:
                raise LookupError("Transcript unavailable")
            entries = record["entries"]
            limit = min(500, max(1, limit))
            offset = max(0, len(entries) - limit) if tail else max(0, offset)
            return {
                "entries": entries[offset:offset + limit], "total": len(entries),
                "offset": offset, "next": offset + limit if offset + limit < len(entries) else None,
                "malformed": record["malformed"],
            }
