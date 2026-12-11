"""Parse recorded Codex events without making model requests."""

import json
import re
from pathlib import Path

from .activity import Activity
from .skill_usage import SkillUsage
from .token_usage import TokenMeter
from .common import number, obj, parse_time, redact, shorten, text

TOKEN_KEYS = (
    "input_tokens", "cached_input_tokens", "output_tokens",
    "reasoning_output_tokens", "total_tokens",
)
TOOL_CALLS = {
    "function_call", "custom_tool_call", "local_shell_call",
    "web_search_call", "mcp_tool_call",
}
TOOL_RESULTS = {"function_call_output", "custom_tool_call_output", "mcp_tool_call_output"}
CONTEXT_TAGS = (
    "skill", "skills", "environment_context", "system-reminder",
    "developer_instructions", "subagent_notification",
)
CONTEXT_NAMES = "|".join(re.escape(tag) for tag in CONTEXT_TAGS)
CONTEXT_BLOCK = re.compile(
    r"<(" + CONTEXT_NAMES + r")\b[^>]*>.*?</\1\s*>", re.S | re.I
)
CONTEXT_START = re.compile(
    r"^(?:<(?:" + CONTEXT_NAMES + r"|permissions instructions)\b|# AGENTS\.md instructions)", re.I
)


def user_goal(value):
    # Notifications and injected context are not new user assignments.
    value = CONTEXT_BLOCK.sub("", value).strip()
    return "" if CONTEXT_START.match(value) else value



def token_values(usage):
    return {key: number(usage.get(key)) for key in TOKEN_KEYS}


def spawn_metadata(meta):
    source = obj(meta.get("source"))
    subagent = obj(source.get("subagent") or source.get("sub_agent"))
    spawn = obj(subagent.get("thread_spawn"))
    return (
        spawn.get("parent_thread_id") or meta.get("parent_thread_id"),
        spawn.get("agent_nickname") or meta.get("agent_nickname"),
        spawn.get("agent_role") or meta.get("agent_role"),
    )


class Transcript:
    def __init__(self, detail=False):
        self.detail = detail
        self.meta = {}
        self.entries = []
        self.recent = []
        self.fallback_messages = []
        self.message_count = 0
        self.tokens = token_values({})
        self.token_meter = TokenMeter()
        self.usage_records = []
        self.cumulative = False
        self.usage_at = None
        self.limits = None
        self.status = "unknown"
        self.model = None
        self.usage_models = set()
        self.start = self.last = self.turn_start = None
        self.task = self.summary = self.tool = ""
        self.pending = {}
        self.turns = self.malformed = 0
        self.tools_started = self.tools_finished = 0
        self.last_result = self.last_error = ""
        self.updates = []
        self.plan = []
        self.activity = Activity()
        self.skill_usage = SkillUsage()

    def add(self, timestamp, kind, value):
        value = redact(value)
        if not value:
            return
        entry = {"time": timestamp, "kind": kind, "text": value}
        self.recent.append({**entry, "text": value[:1000]})
        self.recent = self.recent[-8:]
        if self.detail:
            self.entries.append(entry)

    def message(self, timestamp, role, value, recorded=True):
        if role in {"user", "developer", "system"}:
            self.skill_usage.injection(value, timestamp)
        if role == "user":
            goal = user_goal(value)
            if goal:
                self.task = goal
        elif role == "assistant" and value:
            self.summary = value
        if role == "assistant" and value:
            update = {"time": timestamp, "text": shorten(redact(value), 500)}
            if not self.updates or self.updates[-1]["text"] != update["text"]:
                self.updates = (self.updates + [update])[-5:]
        if recorded:
            self.message_count += 1
            self.add(timestamp, role, value)
        else:
            self.fallback_messages.append((timestamp, role, value))

    def event(self, timestamp, payload):
        kind = payload.get("type")
        if kind == "token_count":
            usage = obj(obj(payload.get("info")).get("total_token_usage"))
            if usage:
                self.tokens = token_values(usage)
                self.usage_models.add(self.model or "")
                self.token_meter.observe(parse_time(timestamp), self.tokens, self.model)
                self.cumulative = True
                self.usage_at = timestamp
            if isinstance(payload.get("rate_limits"), dict):
                self.limits = payload["rate_limits"]
        elif kind in {"task_started", "turn_started"}:
            self.plan = []
            self.status = "working"
            self.turns += 1
            self.turn_start = parse_time(timestamp)
        elif kind in {"task_complete", "turn_completed"}:
            self.status = "idle"
            self.finish_turn()
        elif kind in {"turn_aborted", "task_failed", "error"}:
            self.status = "interrupted" if kind == "turn_aborted" else "error"
            self.finish_turn()
            self.last_error = shorten(redact(text(payload.get("message") or kind)), 400)
            self.add(timestamp, "event", text(payload.get("message") or kind))
        elif kind in {"exec_command_begin", "exec_command_end"}:
            self.activity.exec_event(payload, timestamp, finished=kind == "exec_command_end")
            self.skill_usage.exec_event(payload, timestamp, finished=kind == "exec_command_end")
        elif kind in {"user_message", "agent_message"}:
            role = "user" if kind == "user_message" else "assistant"
            self.message(timestamp, role, text(payload.get("message")), recorded=False)

    def finish_turn(self):
        self.pending.clear()
        self.activity.pending.clear()
        self.turn_start = None

    def response(self, timestamp, payload):
        kind = payload.get("type")
        if kind == "message" and payload.get("role") in {"developer", "system"}:
            self.skill_usage.injection(text(payload.get("content")), timestamp)
        elif kind == "message" and payload.get("role") in {"user", "assistant", "tool"}:
            self.message(timestamp, payload["role"], text(payload.get("content")))
        elif kind in TOOL_CALLS:
            self.tools_started += 1
            name = payload.get("name") or kind
            raw_argument = payload.get("arguments") or payload.get("input") or payload.get("action") or ""
            # Preserve structured tool arguments; text() may discard command fields.
            argument = json.dumps(raw_argument, ensure_ascii=False) if isinstance(raw_argument, (dict, list)) else text(raw_argument)
            self.tool = f"{name}: {shorten(argument, 180)}"
            call_id = payload.get("call_id") or payload.get("id")
            if name.rsplit(".", 1)[-1] == "update_plan":
                try:
                    plan = obj(json.loads(argument)).get("plan")
                    if isinstance(plan, list):
                        self.plan = [{"step": shorten(redact(str(item.get("step", ""))), 250), "status": item.get("status")} for item in plan[:30] if isinstance(item, dict)]
                except ValueError:
                    pass
            self.activity.begin(name, argument, call_id, timestamp)
            self.skill_usage.begin(name, argument, call_id)
            if call_id:
                self.pending[call_id] = self.tool
            self.add(timestamp, "tool_call", f"{name}\n{argument}")
        elif kind in TOOL_RESULTS:
            self.tools_finished += 1
            call = self.pending.pop(payload.get("call_id"), None)
            output = text(payload.get("output") or payload.get("content"))
            self.activity.complete(payload.get("call_id"), output, timestamp)
            self.skill_usage.complete(payload.get("call_id"), output, timestamp)
            self.last_result = shorten(redact((call + " → " if call else "") + output), 600)
            self.add(timestamp, "tool_output", output)

    def accept(self, record):
        kind, payload = record.get("type"), obj(record.get("payload"))
        timestamp = record.get("timestamp")
        time = parse_time(timestamp)
        if time is not None:
            self.start = time if self.start is None else min(self.start, time)
            self.last = time if self.last is None else max(self.last, time)
        if kind == "session_meta" and not self.meta:
            self.meta = payload
            self.model = payload.get("model")
        elif kind == "turn_context":
            self.model = payload.get("model") or self.model
        elif kind == "event_msg":
            self.event(timestamp, payload)
        elif kind == "response_item":
            self.response(timestamp, payload)
        elif kind == "token_usage_record":
            usage = obj(payload.get("token_usage") or payload.get("usage") or payload)
            self.usage_records.append((payload.get("response_id"), token_values(usage), timestamp, payload.get("model") or self.model))
        elif kind in {"item.started", "item.updated", "item.completed"}:
            item = obj(record.get("item") or payload.get("item"))
            if item.get("type") == "command_execution":
                self.activity.exec_event(item, timestamp, finished=kind == "item.completed")
                self.skill_usage.exec_event(item, timestamp, finished=kind == "item.completed")
            elif item.get("type") == "agent_message":
                self.message(timestamp, "assistant", text(item.get("text")), recorded=False)
        elif kind == "compacted":
            self.add(timestamp, "event", "Context compacted")

    def finish(self, path, mtime):
        if not self.meta.get("id"):
            return None
        if not self.message_count:
            for timestamp, role, value in self.fallback_messages:
                self.add(timestamp, role, value)
        if not self.cumulative and self.usage_records:
            seen, rows = set(), []
            for response_id, usage, timestamp, model in self.usage_records:
                if response_id and response_id in seen:
                    continue
                if response_id:
                    seen.add(response_id)
                rows.append(usage)
                self.usage_models.add(model or "")
                self.usage_at = timestamp
            self.tokens = {
                key: sum(row[key] for row in rows) if all(row[key] is not None for row in rows) else None
                for key in TOKEN_KEYS
            }
        parent, nickname, role = spawn_metadata(self.meta)
        result = {
            "id": str(self.meta["id"]), "parent": str(parent) if parent else None,
            "session_id": self.meta.get("session_id"),
            "name": nickname or role or ("Agent" if parent else "Orchestrator"),
            "role": role or ("subagent" if parent else "leader"),
            "cwd": self.meta.get("cwd") or "", "model": self.model,
            "start": parse_time(self.meta.get("timestamp")) or self.start or mtime,
            "last": self.last or mtime, "status": self.status,
            "task": shorten(redact(self.task), 1600),
            "summary": shorten(redact(self.summary), 400),
            "tool": redact(self.tool), "turn_start": self.turn_start,
            "pending": [redact(value) for value in self.pending.values()][-5:],
            "tokens": self.tokens, "usage_at": self.usage_at,
            "usage_models": sorted(self.usage_models),
            "token_intervals": self.token_meter.snapshot(),
            "usage_source": "cumulative" if self.cumulative else ("response records" if self.usage_records else None),
            "limits": self.limits, "malformed": self.malformed, "path": str(path),
            "turns": self.turns, "recent": self.recent,
            "used_skills": self.skill_usage.snapshot(),
            "progress": {
                "tools_started": self.tools_started, "tools_finished": self.tools_finished,
                "last_result": self.last_result, "last_error": self.last_error,
                "updates": self.updates,
                "plan": self.plan,
                "activity": self.activity.snapshot(),
            },
        }
        if self.detail:
            result["entries"] = self.entries
        return result


class TranscriptReader:
    def __init__(self):
        self.cache = {}

    def read(self, path, detail=False):
        path = Path(path)
        key = str(path)
        try:
            stat = path.stat()
            version = (stat.st_size, stat.st_mtime_ns)
            cached = self.cache.get(key)
            if not detail and cached and cached[0] == version:
                return cached[1]
            transcript = Transcript(detail)
            with path.open("rb") as stream:
                while stream.tell() < stat.st_size:
                    line = stream.readline(stat.st_size - stream.tell())
                    if not line:
                        break
                    try:
                        transcript.accept(obj(json.loads(line)))
                    except (ValueError, UnicodeError):
                        transcript.malformed += 1
        except OSError:
            return None
        result = transcript.finish(path, stat.st_mtime)
        if result is not None and not detail:
            self.cache[key] = (version, result)
        return result

    def prune(self, paths):
        for path in self.cache.keys() - paths:
            del self.cache[path]
