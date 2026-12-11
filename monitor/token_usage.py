"""Aggregate recorded token usage for exactly one session's distinct threads."""

TOKEN_FIELDS = ("total_tokens", "input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens")


def uncached_input(tokens):
    incoming = tokens.get("input_tokens")
    cached = tokens.get("cached_input_tokens")
    if type(incoming) is int and type(cached) is int and 0 <= cached <= incoming:
        return incoming - cached
    return None


def uncached_total(tokens):
    """Full-rate input plus output; cache and reasoning are not counted twice."""
    cached = tokens.get("cached_input_tokens")
    incoming = tokens.get("input_tokens")
    outgoing = tokens.get("output_tokens")
    total = tokens.get("total_tokens")
    if type(cached) is not int or cached < 0:
        return None
    if type(incoming) is int and type(outgoing) is int:
        return incoming - cached + outgoing if 0 <= cached <= incoming and outgoing >= 0 else None
    if type(total) is int and 0 <= cached <= total and (type(incoming) is not int or cached <= incoming):
        return total - cached
    return None


def session_token_usage(agents):
    unique = {agent["id"]: agent for agent in agents}
    totals, coverage = {}, {}
    for key in TOKEN_FIELDS:
        values = [agent.get("tokens", {}).get(key) for agent in unique.values()]
        known = [value for value in values if type(value) is int and value >= 0]
        totals[key] = sum(known) if known else None
        coverage[key] = len(known)
    uncached = [uncached_total(agent.get("tokens", {})) for agent in unique.values()]
    known = [value for value in uncached if value is not None]
    totals["uncached_tokens"] = sum(known) if known else None
    coverage["uncached_tokens"] = len(known)
    return {
        **totals,
        "coverage": coverage,
        "thread_count": len(unique),
    }


# Heuristic thresholds for full-rate input and output tokens (excluding cache).
WINDOW_SECONDS = 300
WARNING_TOKENS = 20_000
HIGH_TOKENS = 60_000


class TokenMeter:
    """Keep only recent deltas between cumulative samples of this thread."""

    def __init__(self):
        self.previous = None
        self.intervals = []

    def observe(self, timestamp, tokens, model=None):
        total = tokens.get("total_tokens")
        cached = tokens.get("cached_input_tokens")
        full_rate = uncached_total(tokens)
        incoming = uncached_input(tokens)
        outgoing = tokens.get("output_tokens")
        if timestamp is None or full_rate is None:
            # Unknown cache cannot be interpreted as zero.
            self.previous = None
            return
        if self.previous is not None:
            start, old_total, old_cached, old_full_rate, old_incoming, old_outgoing, old_model = self.previous
            if timestamp < start:
                return
            reset = full_rate < old_full_rate or cached < old_cached or (
                type(total) is int and type(old_total) is int and total < old_total
            )
            if reset:
                self.intervals.clear()
            elif timestamp - start <= WINDOW_SECONDS:
                split_known = all(type(value) is int for value in (incoming, outgoing, old_incoming, old_outgoing)) and incoming >= old_incoming and outgoing >= old_outgoing
                self.intervals.append({"start": start, "end": timestamp,
                                       "tokens": full_rate - old_full_rate,
                                       "input_tokens": incoming - old_incoming if split_known else None,
                                       "output_tokens": outgoing - old_outgoing if split_known else None,
                                       "model": model if model == old_model else None})
        self.previous = (timestamp, total, cached, full_rate, incoming, outgoing, model)
        self.intervals = [item for item in self.intervals if item["start"] >= timestamp - WINDOW_SECONDS][-2048:]

    def snapshot(self):
        return list(self.intervals)


def recent_token_usage(intervals, now):
    """Observed lower bound, not an extrapolation from a partial window."""
    cutoff = now - WINDOW_SECONDS
    rows = [item for item in intervals if cutoff <= item["start"] <= item["end"] <= now]
    if not rows:
        return {"tokens": None, "per_minute": None,
                "level": "unknown", "window_seconds": WINDOW_SECONDS}
    total = sum(item["tokens"] for item in rows)
    level = "high" if total >= HIGH_TOKENS else "warning" if total >= WARNING_TOKENS else "normal"
    return {"tokens": total,
            "per_minute": round(total * 60 / WINDOW_SECONDS),
            "level": level, "window_seconds": WINDOW_SECONDS}
