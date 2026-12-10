"""Classify recorded tool actions without executing or interpreting shell commands."""

import ast
import json
import re
import shlex

from .common import obj, redact, shorten
from .file_edits import edit_entries, record_edits

PATCH_PATH = re.compile(r"^\*\*\* (?:Add|Update|Delete|Move to) File: (.+)$|^\*\*\* Move to: (.+)$", re.M)
CODE_PATH = re.compile(r"^[\w./@+ -]+\.(?:py|js|jsx|ts|tsx|java|kt|go|rs|sql|css|html|json|ya?ml|toml|md|sh|xml|vue|svelte|rb|c|cpp|h|cs|txt|ini|cfg)$", re.I)


def arguments(raw):
    try:
        return obj(json.loads(raw))
    except (ValueError, TypeError):
        return {}


def unique_paths(values):
    return list(dict.fromkeys(redact(str(value)) for value in values if value))[:20]


def command_text(data):
    """Extract recorded shell commands from common exec argument shapes."""
    for key in ("cmd", "command", "argv", "script"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            if len(value) >= 3 and value[0].rsplit("/", 1)[-1] in {"sh", "bash", "zsh"} and value[1] in {"-c", "-lc", "-cl"}:
                return value[2]
            return shlex.join(value)
    for key in ("args", "arguments", "action", "input", "parameters"):
        nested = data.get(key)
        if isinstance(nested, dict):
            command = command_text(nested)
            if command:
                return command
        elif isinstance(nested, str):
            parsed = arguments(nested)
            if parsed:
                command = command_text(parsed)
                if command:
                    return command
    return ""


WRAPPER = re.compile(r"\btools\.(?:exec_command|shell|exec)\s*\(")
STATIC_COMMAND = re.compile(
    r"""\b(?:cmd|command)\s*:\s*("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
)


def unwrap_command(command):
    """Extract a literal shell command from a recorded JS wrapper, without executing it."""
    if not WRAPPER.search(command):
        return command
    commands = []
    for call in WRAPPER.split(command)[1:]:
        match = STATIC_COMMAND.search(call)
        if not match:
            continue
        literal = match.group(1)
        try:
            value = json.loads(literal) if literal.startswith('"') else ast.literal_eval(literal)
        except (ValueError, SyntaxError):
            continue
        if isinstance(value, str) and value.strip():
            commands.append(value)
    return " ; ".join(commands)


def classify(name, raw):
    data = arguments(raw)
    tool = name.rsplit(".", 1)[-1]
    command = command_text(data)
    if not command and tool in {"exec", "exec_command", "shell", "local_shell_call"}:
        if isinstance(data.get("input"), str):
            command = data["input"]
        elif not data and not raw.lstrip().startswith(("{", "[")):
            command = raw
    code = data.get("code")
    if not command and isinstance(code, str):
        command = code
    wrapper_text = command
    command = unwrap_command(command)
    polling = bool(re.search(r"\btools\.write_stdin\s*\(", wrapper_text)) and not WRAPPER.search(wrapper_text)
    if polling:
        command = ""
    patch = data.get("patch") or data.get("input") or raw
    paths = [a or b for a, b in PATCH_PATH.findall(str(patch))]
    explicit = [data[key] for key in ("path", "file_path", "filename") if isinstance(data.get(key), str)]
    targets = data.get("ids") or data.get("agent_ids") or data.get("targets") or []
    if isinstance(targets, str):
        targets = [targets]
    result = {"kind": "tool", "label": "Wywołuje " + name, "files": [], "command": "",
              "targets": [str(value) for value in targets] if isinstance(targets, list) else []}
    if polling or tool == "write_stdin":
        result.update(kind="poll", label="Sprawdza wynik rozpoczętej operacji")
    elif tool in {"spawn_agent", "spawn_agents", "spawn_agents_on_csv"}:
        result.update(kind="delegate", label="Deleguje zadanie do subagenta")
    elif tool in {"wait", "wait_agent", "wait_agents"}:
        result.update(kind="wait", label="Czeka na wynik subagentów")
    elif tool in {"send_input", "send_message", "resume_agent"}:
        result.update(kind="coordinate", label="Przekazuje instrukcje agentowi")
    elif tool == "apply_patch" or paths:
        result.update(kind="edit", label="Modyfikuje kod", files=unique_paths(paths + explicit))
    elif tool in {"update_plan", "plan"}:
        result.update(kind="plan", label="Aktualizuje plan pracy")
    elif command:
        try:
            words = shlex.split(command)
        except ValueError:
            words = []
        paths = unique_paths([word for word in words if CODE_PATH.fullmatch(word)] + explicit)
        result.update(command=shorten(redact(command), 400), files=paths)
        if re.search(r"\b(?:pytest|unittest|jest|vitest|playwright\s+test|mvn\s+(?:test|verify)|gradle\s+test|npm\s+(?:run\s+)?test|go\s+test|cargo\s+test)\b", command):
            result.update(kind="test", label="Uruchamia testy")
        elif re.search(r"(?:^|[;&|]\s*|\bsudo\s+)(?:\S*/)?rm\s+(?:-\S+\s+)*\S+", command):
            result.update(kind="cleanup", label="Usuwa pliki lub katalogi")
            targets = []
            for index, word in enumerate(words):
                if word == "rm" or word.endswith("/rm"):
                    for target in words[index + 1:]:
                        if target in {";", "&&", "||", "|"}:
                            break
                        if not target.startswith("-"):
                            targets.append(target)
                    break
            result["files"] = unique_paths(targets)
        elif re.search(r"\bdocker(?:\s+compose)?\b.*\b(?:ps|stats|logs|inspect)\b", command):
            result.update(kind="inspect", label="Sprawdza kontenery Docker")
        elif re.search(r"\bdocker\s+compose\b", command):
            if re.search(r"\b(?:up|start|run)\b", command):
                result.update(kind="docker", label="Uruchamia środowisko Docker Compose")
            elif re.search(r"\b(?:down|stop|kill)\b", command):
                result.update(kind="docker", label="Zatrzymuje środowisko Docker Compose")
            elif re.search(r"\bbuild\b", command):
                result.update(kind="build", label="Buduje obrazy Docker")
            else:
                result.update(kind="docker", label="Sprawdza konfigurację Docker Compose")
        elif re.search(r"\b(?:git\s+(?:diff|status|log|show)|rg|grep|cat|sed\s+-n|head|tail|find|ls)\b", command) and not re.search(r"(?<![<])>(?![=>])|\bsed\s+-i\b|\btee\b", command):
            result.update(kind="inspect", label="Analizuje kod lub pliki")
        elif re.search(r"\bsed\s+-i\b|\btee\b|(?<![<])>(?![=>])", command):
            result.update(kind="possible_edit", label="Polecenie może zapisywać pliki")
        else:
            result.update(kind="command", label="Wykonuje polecenie")
    elif tool in {"exec", "exec_command", "shell", "local_shell_call"}:
        description = data.get("description") or data.get("title")
        result.update(kind="command", label="Wykonuje polecenie")
        if isinstance(description, str) and not WRAPPER.search(description):
            result["command"] = shorten(redact(description), 160)
    elif explicit:
        result["files"] = unique_paths(explicit)
        if name in {"write_file", "edit_file", "replace_file", "create_file", "update_file"}:
            result.update(kind="edit", label="Modyfikuje pliki")
        elif name in {"read_file", "read"}:
            result.update(kind="inspect", label="Czyta pliki")
    result["edits"] = edit_entries(result, str(patch))
    return result


def spawn_id(raw):
    data = arguments(raw)
    value = data.get("agent_id") or data.get("thread_id")
    return value if isinstance(value, str) and value else None


def exit_code(raw):
    match = re.search(r"(?:Process exited with code|Exit code|exit_code)\s*[:=]?\s*(-?\d+)", raw, re.I)
    return int(match.group(1)) if match else None


class Activity:
    """Track actions, results and delegation as separate evidence."""

    def __init__(self):
        self.pending = {}
        self.last = None
        self.files = {}
        self.edits = {}
        self.children = {}
        self.timeline = []

    def remember(self, action):
        self.timeline = (self.timeline + [dict(action)])[-12:]
        self.last = action

    def begin(self, name, raw, call_id, timestamp):
        action = dict(classify(name, raw), time=timestamp, outcome="requested")
        if call_id:
            self.pending[call_id] = (action, name, raw)
        for path in action["files"]:
            self.files[path] = {"path": path, "kind": action["kind"], "time": timestamp, "outcome": "requested"}
        record_edits(self.edits, action, timestamp, "requested")
        self.remember(action)

    def exec_event(self, payload, timestamp, finished=False):
        """Actual shell events carry commands even when the outer exec call is opaque."""
        call_id = payload.get("call_id") or payload.get("id")
        raw = json.dumps(payload, ensure_ascii=False)
        if not command_text(payload):
            if finished and call_id:
                self.complete(call_id, "Exit code: " + str(payload.get("exit_code", "")), timestamp)
            return
        action = dict(classify("exec_command", raw), time=timestamp, outcome="requested")
        if call_id:
            self.pending[call_id] = (action, "exec_command", raw)
        if finished:
            if call_id:
                self.complete(call_id, "Exit code: " + str(payload.get("exit_code", "")) + "\n" + str(payload.get("aggregated_output") or "")[:1000], timestamp)
            else:
                record_edits(self.edits, action, timestamp, "result_recorded")
                self.remember(dict(action, outcome="result_recorded"))
        else:
            record_edits(self.edits, action, timestamp, "requested")
            self.remember(action)

    def complete(self, call_id, output, timestamp):
        previous = self.pending.pop(call_id, None)
        if not previous:
            return
        action, name, raw = previous
        code = exit_code(output)
        outcome = "error" if code not in (0, None) else "result_recorded"
        if action["kind"] == "edit" and re.search(r"(?m)^(?:Success\. Updated the following files:|Applied patch)", output):
            outcome = "reported_success"
        elif code == 0:
            outcome = "exit_0"
        completed = dict(action, time=timestamp, outcome=outcome, result=shorten(redact(output), 300))
        for path in action["files"]:
            self.files[path] = {"path": path, "kind": action["kind"], "time": timestamp, "outcome": outcome}
        record_edits(self.edits, action, timestamp, outcome)
        if name == "spawn_agent":
            child_id = spawn_id(output)
            if child_id:
                data = arguments(raw)
                self.children[child_id] = {
                    "id": child_id, "task": shorten(redact(str(data.get("message") or data.get("prompt") or "")), 400),
                    "role": shorten(str(data.get("agent_type") or ""), 80), "time": timestamp,
                }
        self.remember(completed)

    def snapshot(self):
        return {
            "current": [item[0] for item in self.pending.values()][-5:],
            "last": self.last,
            "files": list(self.files.values())[-30:],
            "edits": list(self.edits.values())[-30:],
            "children": list(self.children.values())[-100:],
            "timeline": self.timeline,
        }
