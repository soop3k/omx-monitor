"""Per-agent file edit evidence derived only from recorded tool calls/results."""

import re
from .common import redact

HEADER = re.compile(r"^\*\*\* (Add|Update|Delete|Move to) File: (.+)$|^\*\*\* Move to: (.+)$")
OPS = {"Add": "add", "Update": "update", "Delete": "delete", "Move to": "rename"}

# Capture names of affected definitions only. Never retain source snippets.
SYMBOL = re.compile(r"^\s*(?:(?:export|default|public|private|protected|static|async|abstract)\s+)*(?:def|class|function|interface|type|struct|enum|trait|fn)\s+([A-Za-z_][A-Za-z0-9_]{0,79})\b")


def add_symbol(change, value):
    match = SYMBOL.match(value)
    if match:
        name = match.group(1)
        if name not in change["symbols"] and len(change["symbols"]) < 8:
            change["symbols"].append(name)


def ranked_edits(edits):
    """Confirmed edits before possible writes; larger recorded patches first."""
    return sorted(reversed(edits), key=lambda item: (
        item.get("outcome") != "error",
        item.get("operation") != "possible",
        (item.get("added") or 0) + (item.get("removed") or 0),
    ), reverse=True)



def patch_changes(patch):
    changes = {}
    current = None
    for line in patch.splitlines():
        match = HEADER.match(line)
        if match:
            operation, path, moved = match.groups()
            path = redact(path or moved)
            current = {"path": path, "operation": OPS.get(operation, "rename"), "added": 0, "removed": 0, "symbols": []}
            changes[path] = current
        elif current is not None:
            if line.startswith("+"):
                current["added"] += 1
                add_symbol(current, line[1:])
            elif line.startswith("-"):
                current["removed"] += 1
                add_symbol(current, line[1:])
            elif line.startswith("@@"):
                add_symbol(current, line.strip("@ ").strip())
    return list(changes.values())[:30]


def edit_entries(action, patch=""):
    """Never infer edits from a read, test or generic shell command."""
    if action["kind"] not in {"edit", "possible_edit"}:
        return []
    exact = {item["path"]: item for item in patch_changes(patch)}
    return [
        exact.get(path, {"path": path, "operation": "possible" if action["kind"] == "possible_edit" else "update"})
        for path in action["files"][:30]
    ]


def record_edits(store, action, timestamp, outcome):
    for change in action.get("edits", []):
        path = change["path"]
        # Reinsert so most recently touched files appear first.
        store.pop(path, None)
        store[path] = {**change, "time": timestamp, "outcome": outcome}
    while len(store) > 100:
        del store[next(iter(store))]
