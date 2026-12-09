"""Shared parsing and display helpers."""

import datetime as dt
import json
import re


def obj(value):
    return value if isinstance(value, dict) else {}


def parse_time(value):
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def number(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(text(item) for item in value if isinstance(item, (str, dict)))
    if isinstance(value, dict):
        for key in ("text", "message", "output", "content", "arguments"):
            if key in value:
                return text(value[key])
        return json.dumps(value, ensure_ascii=False)
    return "" if value is None else str(value)


def shorten(value, limit=240):
    return " ".join(value.split())[:limit]


def redact(value):
    """Best-effort masking; not a security boundary."""
    value = re.sub(
        r"(?i)(\b(?:api[_-]?key|access[_-]?token|password|authorization|client[_-]?secret)\s*[=:]\s*[\"']?)([^\s,;\"']+)",
        r"\1[REDACTED]", value,
    )
    value = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [REDACTED]", value)
    return re.sub(r"\bsk-[A-Za-z0-9_-]{16,}", "[REDACTED]", value)


def read_json(path):
    try:
        return obj(json.loads(path.read_text(errors="replace")))
    except (OSError, ValueError):
        return {}
