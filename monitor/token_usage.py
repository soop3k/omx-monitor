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
