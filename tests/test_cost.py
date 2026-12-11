"""API-equivalent estimates use only attributable uncached input and output."""
import unittest

from monitor.common import parse_time
from monitor.cost import agent_cost, cost_level, cost_usd, session_cost
from monitor.token_usage import TokenMeter
from monitor.transcript import Transcript


class CostTest(unittest.TestCase):
    def test_prices_and_reasoning_subset(self):
        agent = {
            "usage_models": ["gpt-6.2-sol"],
            "tokens": {"input_tokens": 1_000_000, "cached_input_tokens": 900_000,
                       "output_tokens": 20_000, "reasoning_output_tokens": 15_000},
        }
        self.assertAlmostEqual(agent_cost(agent, 1000)["total_usd"], .4)
        self.assertAlmostEqual(cost_usd("gpt-6.2-astra", 100_000, 20_000), 1.6)
        self.assertAlmostEqual(cost_usd("gpt-6-luna", 1_000_000, 1_000_000), .6)

    def test_cache_only_growth_does_not_create_cost(self):
        meter = TokenMeter()
        meter.observe(1000, {"input_tokens": 100, "cached_input_tokens": 0,
                            "output_tokens": 10, "total_tokens": 110}, "gpt-6.2-sol")
        meter.observe(1050, {"input_tokens": 1_000_100, "cached_input_tokens": 1_000_000,
                            "output_tokens": 10, "total_tokens": 1_000_110}, "gpt-6.2-sol")
        value = agent_cost({"token_intervals": meter.snapshot()}, 1050)
        self.assertEqual(value["recent_usd"], 0)
        self.assertEqual(value["hourly_usd"], 0)
        self.assertEqual(value["level"], "normal")

    def test_recent_window_split_and_projection(self):
        meter = TokenMeter()
        meter.observe(1000, {"input_tokens": 100, "cached_input_tokens": 0,
                            "output_tokens": 0, "total_tokens": 100}, "gpt-6.2-astra")
        meter.observe(1100, {"input_tokens": 100_100, "cached_input_tokens": 0,
                            "output_tokens": 30_000, "total_tokens": 130_100}, "gpt-6.2-astra")
        agent = {"token_intervals": meter.snapshot()}
        value = agent_cost(agent, 1100)
        self.assertEqual(value["recent_usd"], 2)
        self.assertEqual(value["hourly_usd"], 24)
        self.assertEqual(value["level"], "high")
        self.assertIsNone(agent_cost(agent, 1401)["recent_usd"])

    def test_unknown_and_mixed_model_are_not_repriced(self):
        tokens = {"input_tokens": 1000, "cached_input_tokens": 0, "output_tokens": 100}
        for models in ([], [""], ["unknown-model"], ["gpt-6.2-sol", "gpt-6.2-astra"]):
            self.assertIsNone(agent_cost({"tokens": tokens, "usage_models": models}, 1000)["total_usd"])
        self.assertIsNone(cost_usd("gpt-6.2-sol", None, 100))
        self.assertIsNone(cost_usd("gpt-6.2-sol", -1, 100))
        meter = TokenMeter()
        meter.observe(1000, tokens, "gpt-6.2-sol")
        meter.observe(1100, {**tokens, "input_tokens": 2000}, "gpt-6.2-astra")
        self.assertIsNone(agent_cost({"token_intervals": meter.snapshot()}, 1100)["recent_usd"])

    def test_partial_recent_estimates_keep_alerts_but_not_false_green(self):
        rows = [
            {"start": 900, "end": 950, "model": "unpriced", "input_tokens": 500, "output_tokens": 100},
            {"start": 950, "end": 1000, "model": "gpt-6.2-sol", "input_tokens": 1000, "output_tokens": 100},
        ]
        value = agent_cost({"token_intervals": rows}, 1000)
        self.assertFalse(value["recent_complete"])
        self.assertEqual(value["level"], "unknown")
        rows[1]["output_tokens"] = 100_000
        self.assertEqual(agent_cost({"token_intervals": rows}, 1000)["level"], "high")

    def test_thresholds_and_session_coverage(self):
        self.assertEqual([cost_level(v) for v in (None, 0, .499, .5, 1, 3)],
                         ["unknown", "normal", "normal", "warning", "high", "critical"])
        a = {"id": "a", "cost": {"total_usd": 2, "recent_usd": .1}}
        b = {"id": "b", "cost": {"total_usd": None, "recent_usd": None}}
        self.assertEqual(session_cost([a, a, b]),
                         {"total_usd": 2, "recent_usd": .1, "priced_threads": 1,
                          "recent_threads": 1, "thread_count": 2})
        self.assertIsNone(session_cost([b])["total_usd"])

    def test_parser_records_usage_models(self):
        t = Transcript()
        t.accept({"type": "session_meta", "timestamp": "2026-12-11T10:00:00Z",
                  "payload": {"id": "a", "model": "gpt-6.2-sol"}})
        def sample(time, incoming, cached, outgoing):
            t.event(time, {"type": "token_count", "info": {"total_token_usage": {
                "input_tokens": incoming, "cached_input_tokens": cached,
                "output_tokens": outgoing, "total_tokens": incoming + outgoing}}})
        sample("2026-12-11T10:00:01Z", 100, 0, 10)
        sample("2026-12-11T10:01:00Z", 100_100, 90_000, 1010)
        now = parse_time("2026-12-11T10:01:00Z")
        data = t.finish("/tmp/rollout.jsonl", now)
        self.assertEqual(data["usage_models"], ["gpt-6.2-sol"])
        self.assertAlmostEqual(agent_cost(data, now)["recent_usd"], .03)
        t.accept({"type": "turn_context", "timestamp": "2026-12-11T10:01:01Z",
                  "payload": {"model": "gpt-6.2-astra"}})
        sample("2026-12-11T10:02:00Z", 200_100, 90_000, 2010)
        data = t.finish("/tmp/rollout.jsonl", now)
        self.assertIsNone(agent_cost(data, now)["total_usd"])


if __name__ == "__main__":
    unittest.main()
