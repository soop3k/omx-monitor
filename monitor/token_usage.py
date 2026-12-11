"""Aggregate recorded token usage for exactly one session's distinct threads."""

TOKEN_FIELDS = ("total_tokens", "input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens")


def session_token_usage(agents):
    unique = {agent["id"]: agent for agent in agents}
    totals, coverage = {}, {}
    for key in TOKEN_FIELDS:
        values = [agent.get("tokens", {}).get(key) for agent in unique.values()]
        known = [value for value in values if type(value) is int and value >= 0]
        totals[key] = sum(known) if known else None
        coverage[key] = len(known)
    return {
        **totals,
        "coverage": coverage,
        "thread_count": len(unique),
    }


# Heuristic thresholds for recorded total tokens, including cached input.
WINDOW_SECONDS = 300
WARNING_TOKENS = 100_000
HIGH_TOKENS = 300_000


class TokenMeter:
    """Keep only recent deltas between cumulative samples of this thread."""

    def __init__(self):
        self.previous = None
        self.intervals = []

    def observe(self, timestamp, tokens):
        total = tokens.get("total_tokens")
        cached = tokens.get("cached_input_tokens")
        if timestamp is None or type(total) is not int or total < 0:
            return
        if self.previous is not None:
            start, old_total, old_cached = self.previous
            if timestamp < start:
                return
            if total < old_total:
                # A reset is not consumption. Start a new baseline.
                self.intervals.clear()
            elif timestamp - start <= WINDOW_SECONDS:
                delta = total - old_total
                cached_delta = None
                if type(cached) is int and type(old_cached) is int:
                    candidate = cached - old_cached
                    if 0 <= candidate <= delta:
                        cached_delta = candidate
                self.intervals.append({"start": start, "end": timestamp,
                                       "tokens": delta, "cached_tokens": cached_delta})
        self.previous = (timestamp, total, cached)
        self.intervals = [item for item in self.intervals if item["start"] >= timestamp - WINDOW_SECONDS][-2048:]

    def snapshot(self):
        return list(self.intervals)


def recent_token_usage(intervals, now):
    """Observed lower bound, not an extrapolation from a partial window."""
    cutoff = now - WINDOW_SECONDS
    rows = [item for item in intervals if cutoff <= item["start"] <= item["end"] <= now]
    if not rows:
        return {"tokens": None, "cached_tokens": None, "per_minute": None,
                "level": "unknown", "window_seconds": WINDOW_SECONDS}
    total = sum(item["tokens"] for item in rows)
    cached = sum(item["cached_tokens"] for item in rows) if all(
        item["cached_tokens"] is not None for item in rows
    ) else None
    level = "high" if total >= HIGH_TOKENS else "warning" if total >= WARNING_TOKENS else "normal"
    return {"tokens": total, "cached_tokens": cached,
            "per_minute": round(total * 60 / WINDOW_SECONDS),
            "level": level, "window_seconds": WINDOW_SECONDS}
