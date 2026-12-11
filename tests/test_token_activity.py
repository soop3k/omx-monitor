"""Regression tests for cache-excluded per-thread token consumption alerts."""
import unittest
from monitor.token_usage import TokenMeter, recent_token_usage, uncached_total, uncached_input, session_token_usage
from monitor.transcript import Transcript


class TokenMeterTest(unittest.TestCase):
    def test_thresholds_use_uncached_deltas_not_lifetime_total(self):
        meter = TokenMeter()
        meter.observe(1000, {"total_tokens": 9_000_000, "cached_input_tokens": 8_000_000})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1000)["level"], "unknown")
        meter.observe(1030, {"total_tokens": 9_099_999, "cached_input_tokens": 8_080_000})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1030)["tokens"], 19_999)
        self.assertEqual(recent_token_usage(meter.snapshot(), 1030)["level"], "normal")
        meter.observe(1060, {"total_tokens": 9_100_000, "cached_input_tokens": 8_080_000})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1060)["level"], "warning")
        meter.observe(1090, {"total_tokens": 9_300_000, "cached_input_tokens": 8_240_000})
        result = recent_token_usage(meter.snapshot(), 1090)
        self.assertEqual(result["tokens"], 60_000)
        self.assertEqual(result["per_minute"], 12_000)
        self.assertEqual(result["level"], "high")

    def test_cached_only_growth_does_not_trigger_alert(self):
        meter = TokenMeter()
        meter.observe(1000, {"total_tokens": 100, "cached_input_tokens": 0})
        meter.observe(1010, {"total_tokens": 5_000_100, "cached_input_tokens": 5_000_000})
        result = recent_token_usage(meter.snapshot(), 1010)
        self.assertEqual(result["tokens"], 0)
        self.assertEqual(result["level"], "normal")

    def test_expiry_duplicate_counter_reset_and_missing_cache(self):
        meter = TokenMeter()
        meter.observe(1000, {"total_tokens": 100, "cached_input_tokens": 0})
        meter.observe(1010, {"total_tokens": 300_100, "cached_input_tokens": 0})
        meter.observe(1010, {"total_tokens": 300_100, "cached_input_tokens": 0})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1020)["tokens"], 300_000)
        self.assertEqual(recent_token_usage(meter.snapshot(), 1400)["level"], "unknown")
        meter.observe(1400, {"total_tokens": 500_100, "cached_input_tokens": 0})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1400)["level"], "unknown")
        meter.observe(1410, {"total_tokens": 10, "cached_input_tokens": 0})
        meter.observe(1420, {"total_tokens": 20, "cached_input_tokens": 0})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1420)["tokens"], 10)
        meter.observe(1430, {"total_tokens": 100_000})
        meter.observe(1440, {"total_tokens": 200_000, "cached_input_tokens": 0})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1440)["tokens"], 10)

    def test_uncached_totals_and_partial_session_coverage(self):
        tokens = {"input_tokens": 1000, "cached_input_tokens": 900, "output_tokens": 40,
                  "reasoning_output_tokens": 20, "total_tokens": 1040}
        self.assertEqual(uncached_input(tokens), 100)
        self.assertEqual(uncached_total(tokens), 140)
        self.assertIsNone(uncached_total({"total_tokens": 10000}))
        self.assertIsNone(uncached_total({"input_tokens": 10, "cached_input_tokens": 20, "output_tokens": 40}))
        usage = session_token_usage([{"id": "a", "tokens": tokens},
                                     {"id": "b", "tokens": {"total_tokens": 10000}}])
        self.assertEqual(usage["uncached_tokens"], 140)
        self.assertEqual(usage["coverage"]["uncached_tokens"], 1)

    def test_transcript_meters_are_agent_local(self):
        first, second = Transcript(), Transcript()
        def event(transcript, timestamp, total, cached):
            transcript.event(timestamp, {"type": "token_count", "info": {
                "total_token_usage": {"total_tokens": total, "cached_input_tokens": cached},
            }})
        event(first, "2026-12-11T10:00:00Z", 500_000, 400_000)
        event(first, "2026-12-11T10:01:00Z", 850_000, 650_000)
        event(second, "2026-12-11T10:01:00Z", 100_000_000, 90_000_000)
        from monitor.common import parse_time
        now = parse_time("2026-12-11T10:01:00Z")
        self.assertEqual(recent_token_usage(first.token_meter.snapshot(), now)["level"], "high")
        self.assertEqual(recent_token_usage(second.token_meter.snapshot(), now)["level"], "unknown")


if __name__ == "__main__":
    unittest.main()
