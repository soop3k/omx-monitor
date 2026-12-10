"""Per-agent file edit evidence derived only from recorded tool calls/results."""

import re
from .common import redact

HEADER = re.compile(r"^\*\*\* (Add|Update|Delete|Move to) File: (.+)$|^\*\*\* Move to: (.+)$")
OPS = {"Add": "add", "Update": "update", "Delete": "delete", "Move to": "rename"}


def patch_changes(patch):
    changes = {}
    current = None
    for line in patch.splitlines():
        match = HEADER.match(line)
        if match:
            operation, path, moved = match.groups()
            path = redact(path or moved)
            current = {"path": path, "operation": OPS.get(operation, "rename"), "added": 0, "removed": 0}
            changes[path] = current
        elif current is not None:
            if line.startswith("+"):
                current["added"] += 1
            elif line.startswith("-"):
                current["removed"] += 1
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
