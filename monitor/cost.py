"""Standard short-context API-equivalent estimates, excluding cached input.

Rates in USD per million tokens, verified 2026-12-11:
https://developers.openai.com/api/docs/pricing
No account billing, credits, tool charges or long-context/tier surcharges.
"""
from .token_usage import uncached_input, WINDOW_SECONDS

PRICES = {
    "gpt-6.2-astra": (8.0, 40.0),
    "gpt-6.2-sol": (2.0, 10.0),
    "gpt-6-astra": (10.0, 50.0),
    "gpt-6.1-sol": (2.0, 10.0),
    "gpt-6-sol": (2.0, 10.0),
    "gpt-6.1-terra": (1.0, 5.0),
    "gpt-6-luna": (0.10, 0.50),
}
WARNING_USD = 0.50
HIGH_USD = 1.00
CRITICAL_USD = 3.00


def cost_usd(model, incoming, outgoing):
    rates = PRICES.get(model)
    if not rates or any(type(value) is not int or value < 0 for value in (incoming, outgoing)):
        return None
    return (incoming * rates[0] + outgoing * rates[1]) / 1_000_000


def cost_level(value):
    if value is None:
        return "unknown"
    if value >= CRITICAL_USD:
        return "critical"
    if value >= HIGH_USD:
        return "high"
    if value >= WARNING_USD:
        return "warning"
    return "normal"


def agent_cost(agent, now):
    tokens = agent.get("tokens") or {}
    models = agent.get("usage_models") or []
    # Cumulative totals cannot be safely repriced at the last model after a switch.
    model = models[0] if len(models) == 1 else None
    total = cost_usd(model, uncached_input(tokens), tokens.get("output_tokens"))
    cutoff = now - WINDOW_SECONDS
    rows = [row for row in agent.get("token_intervals", [])
            if cutoff <= row["start"] <= row["end"] <= now]
    costs = [cost_usd(row.get("model"), row.get("input_tokens"), row.get("output_tokens"))
             for row in rows]
    known = [value for value in costs if value is not None]
    recent = round(sum(known), 10) if known else None
    complete = bool(rows) and len(known) == len(rows)
    return {
        "total_usd": round(total, 10) if total is not None else None,
        "recent_usd": recent,
        "hourly_usd": round(recent * 3600 / WINDOW_SECONDS, 10) if recent is not None else None,
        "recent_complete": complete,
        "level": cost_level(recent) if complete or (recent is not None and recent >= WARNING_USD) else "unknown",
        "model": model,
        "window_seconds": WINDOW_SECONDS,
        "basis": "standard_short_context_excluding_cache",
    }


def session_cost(agents):
    unique = {agent["id"]: agent for agent in agents}
    values = [agent.get("cost", {}) for agent in unique.values()]
    known = [value["total_usd"] for value in values if value.get("total_usd") is not None]
    recent = [value["recent_usd"] for value in values if value.get("recent_usd") is not None]
    return {
        "total_usd": round(sum(known), 10) if known else None,
        "recent_usd": round(sum(recent), 10) if recent else None,
        "priced_threads": len(known),
        "recent_threads": len(recent),
        "thread_count": len(unique),
    }
