"""Evidence of skill content loaded by one agent, never the available catalog."""

import json
import re
import shlex
from pathlib import PurePosixPath

from .activity import command_text, unwrap_command
from .common import obj, redact, text

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
BLOCK = re.compile(r"<skill(?:\s[^>]*)?>(.*?)</skill>", re.S)
FAILURE = re.compile(r"(?im)(?:exit(?:ed with)? code|exit_code)\s*[:=]?\s*[1-9]\d*|^.*(?:No such file or directory|Permission denied|command not found)")
SUCCESS = re.compile(r"(?im)(?:exit(?:ed with)? code|exit_code)\s*[:=]?\s*0\b")
FRONT_MATTER = re.compile(r"(?m)^\s*name:\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*$")


def skill_path(value, cwd=None):
    if not isinstance(value, str):
        return None
    path = PurePosixPath(value.strip().strip("'\""))
    if path.name != "SKILL.md":
        return None
    if str(path.parent) == "." and isinstance(cwd, str) and cwd:
        path = PurePosixPath(cwd) / path
    if re.search(r"[;&|<>\x60\n]", str(path)) or not NAME.fullmatch(path.parent.name):
        return None
    return str(path)


def command_segments(command):
    """Split literal shell commands without executing them."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>")
        lexer.whitespace_split = True
        lexer.commenters = ""
        words = list(lexer)
    except ValueError:
        return
    if len(words) >= 3 and PurePosixPath(words[0]).name in {"sh", "bash", "zsh"} and words[1] in {"-c", "-lc", "-cl"}:
        yield from command_segments(words[2])
        return
    segment = []
    for word in words + [";"]:
        if word in {";", "&&", "||", "|", "&"}:
            if segment:
                yield segment
            segment = []
        else:
            segment.append(word)


def shell_targets(command, cwd=None):
    targets = []
    for words in command_segments(unwrap_command(command)):
        if not words or any(word in {">", ">>", "<", "<<", ">&", "<&"} for word in words):
            continue
        reader = PurePosixPath(words[0]).name
        if reader not in {"cat", "sed", "head", "tail", "less", "more"}:
            continue
        if reader == "sed" and ("-n" not in words or any(word.startswith("-i") for word in words)):
            continue
        if reader == "sed" and not any(re.fullmatch(r"\d+(?:,(?:\d+|\$))?p", word) for word in words[1:]):
            continue
        for word in words[1:]:
            path = skill_path(word, cwd)
            if path:
                targets.append(path)
    return list(dict.fromkeys(targets))


def read_targets(name, argument):
    try:
        data = obj(json.loads(argument))
    except (ValueError, TypeError):
        data = {}
    tool = name.rsplit(".", 1)[-1]
    cwd = data.get("workdir") or data.get("cwd")
    if tool in {"read_file", "read"}:
        path = skill_path(data.get("path") or data.get("file_path") or data.get("filename"), cwd)
        return [path] if path else []
    command = command_text(data)
    if not command and isinstance(data.get("code"), str):
        command = data["code"]
    shell_tools = {"exec", "exec_command", "shell", "shell_command", "local_shell_call"}
    if not command and not data and (tool in shell_tools or "tools.exec" in argument):
        command = argument
    return shell_targets(command, cwd) if command and (tool in shell_tools or "tools." in command) else []


def output_names(output):
    """Only recognize skill names in YAML front matter."""
    names = []
    for block in re.findall(r"(?ms)^---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", output):
        match = FRONT_MATTER.search(block)
        if match:
            names.append(match.group(1))
    return list(dict.fromkeys(names))


class SkillUsage:
    def __init__(self):
        self.skills = {}
        self.pending = {}

    def record(self, name, path, source, timestamp):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            return
        entry = self.skills.setdefault(name, {
            "name": name, "paths": [], "sources": [], "first": timestamp, "last": timestamp,
        })
        if path:
            safe_path = redact(path)
            if safe_path not in entry["paths"]:
                entry["paths"].append(safe_path)
        if source not in entry["sources"]:
            entry["sources"].append(source)
        if timestamp:
            entry["last"] = timestamp

    def injection(self, value, timestamp):
        # Codex explicit skill injection: <skill><name>...<path>... body </skill>.
        # Do not count <skills> catalogs or bare references.
        for block in BLOCK.findall(value):
            match = re.search(r"<path>([^<]+)</path>", block)
            path = skill_path(match.group(1)) if match else None
            name = re.search(r"<name>([^<]+)</name>", block)
            body = re.sub(r"<(?:name|path)>.*?</(?:name|path)>", "", block, flags=re.S).strip()
            if path and len(body) >= 20:
                self.record(name.group(1).strip() if name else PurePosixPath(path).parent.name,
                            path, "injected", timestamp)

    def begin(self, name, argument, call_id):
        if not call_id:
            return
        paths = read_targets(name, argument)
        if paths:
            self.pending[call_id] = paths

    def complete(self, call_id, output, timestamp, exit_code=None):
        paths = self.pending.pop(call_id, [])
        if not paths or not output.strip() or FAILURE.search(output):
            return
        if exit_code is not None and exit_code not in (0, "0"):
            return
        body = re.sub(
            r"(?im)^(?:Process exited with code|Exit code|exit_code|Wall time|Chunk ID|Original token count|Final output:|Output:|Command:).*$",
            "", output,
        ).strip()
        if not body:
            return
        names = output_names(body)
        if len(paths) > 1:
            for path in paths:
                name = PurePosixPath(path).parent.name
                if name in names:
                    self.record(name, path, "read", timestamp)
            return
        path = paths[0]
        if len(names) == 1:
            self.record(names[0], path, "read", timestamp)
        elif not names and (exit_code in (0, "0") or SUCCESS.search(output)):
            if body != path and not body.endswith("/SKILL.md"):
                self.record(PurePosixPath(path).parent.name, path, "read", timestamp)

    def exec_event(self, payload, timestamp, finished=False):
        """Raw exec events can expose reads hidden behind an outer wrapper."""
        call_id = payload.get("call_id") or payload.get("id")
        command = command_text(payload)
        if command:
            paths = shell_targets(command, payload.get("cwd") or payload.get("workdir"))
            if paths and call_id:
                self.pending[call_id] = paths
        if not finished or not call_id:
            return
        output = payload.get("aggregated_output")
        if output is None:
            output = payload.get("stdout")
        if output is None:
            output = payload.get("output")
        # A completion without stdout may precede the full tool result.
        if output is not None and text(output).strip():
            self.complete(call_id, text(output), timestamp, payload.get("exit_code"))
        elif payload.get("exit_code") not in (None, 0, "0"):
            self.pending.pop(call_id, None)

    def snapshot(self):
        return list(self.skills.values())
