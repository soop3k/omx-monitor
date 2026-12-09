"""Evidence of skill content loaded by one agent, never the available catalog."""

import json
import re
import shlex
from pathlib import PurePosixPath

from .common import obj, redact

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
BLOCK = re.compile(r"<skill(?:\s[^>]*)?>(.*?)</skill>", re.S)
FAILURE = re.compile(r"(?im)(?:exit(?:ed with)? code|exit_code)\s*[:=]?\s*[1-9]\d*|^.*(?:No such file or directory|Permission denied|command not found)")
SUCCESS = re.compile(r"(?im)(?:exit(?:ed with)? code|exit_code)\s*[:=]?\s*0\b")
FRONT_MATTER = re.compile(r"(?m)^\s*name:\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*$")


def skill_path(value):
    if not isinstance(value, str):
        return None
    path = PurePosixPath(value.strip().strip("'\""))
    return str(path) if path.name == "SKILL.md" and NAME.fullmatch(path.parent.name) else None


def read_target(argument):
    """Recognize straightforward read commands, not listings or mentions."""
    try:
        args = obj(json.loads(argument))
        command = args.get("cmd") or args.get("command")
        if not isinstance(command, str):
            return None
        words = shlex.split(command)
        if len(words) == 3 and PurePosixPath(words[0]).name in {"bash", "sh", "zsh"} and words[1] in {"-c", "-lc"}:
            words = shlex.split(words[2])
    except (ValueError, TypeError):
        return None
    if len(words) < 2:
        return None
    reader = PurePosixPath(words[0]).name
    path = skill_path(words[-1])
    if not path or re.search(r"[;&|<>$\x60\n]", path):
        return None
    options = " ".join(words[1:-1])
    if reader == "cat" and all(word in {"--", "-n", "-b", "-s", "-A"} for word in words[1:-1]):
        return path
    if reader == "sed" and re.fullmatch(r"-n \d+(?:,(?:\d+|\$))?p", options):
        return path
    if reader in {"head", "tail"} and (not options or re.fullmatch(r"(?:-n |--lines=|-)\d+", options)):
        return path
    return None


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
        tool = name.rsplit(".", 1)[-1]
        path = None
        if tool in {"exec_command", "shell", "shell_command"}:
            path = read_target(argument)
        elif tool in {"read_file", "read"}:
            try:
                args = obj(json.loads(argument))
                path = skill_path(args.get("path") or args.get("file_path"))
            except (ValueError, TypeError):
                pass
        if path:
            self.pending[call_id] = path

    def complete(self, call_id, output, timestamp):
        path = self.pending.pop(call_id, None)
        if not path or not output.strip() or FAILURE.search(output):
            return
        name = FRONT_MATTER.search(output)
        if not (name or SUCCESS.search(output)):
            return
        # A successful command with no skill content is not enough.
        body = re.sub(r"(?im)^.*(?:exit(?:ed with)? code|wall time|chunk id|output:|original token count).*$", "", output).strip()
        if not body:
            return
        self.record(name.group(1) if name else PurePosixPath(path).parent.name,
                    path, "read", timestamp)

    def snapshot(self):
        return list(self.skills.values())
