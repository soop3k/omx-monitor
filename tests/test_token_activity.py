"""Regression tests for per-thread token consumption alerts."""
import unittest
from monitor.token_usage import TokenMeter, recent_token_usage
from monitor.transcript import Transcript


class TokenMeterTest(unittest.TestCase):
    def test_thresholds_use_deltas_not_lifetime_total(self):
        meter = TokenMeter()
        meter.observe(1000, {"total_tokens": 9_000_000, "cached_input_tokens": 8_000_000})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1000)["level"], "unknown")
        meter.observe(1030, {"total_tokens": 9_099_999, "cached_input_tokens": 8_080_000})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1030)["level"], "normal")
        meter.observe(1060, {"total_tokens": 9_100_000, "cached_input_tokens": 8_080_000})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1060)["level"], "warning")
        meter.observe(1090, {"total_tokens": 9_300_000, "cached_input_tokens": 8_200_000})
        result = recent_token_usage(meter.snapshot(), 1090)
        self.assertEqual(result["tokens"], 300_000)
        self.assertEqual(result["cached_tokens"], 200_000)
        self.assertEqual(result["per_minute"], 60_000)
        self.assertEqual(result["level"], "high")

    def test_expiry_duplicate_and_counter_reset(self):
        meter = TokenMeter()
        meter.observe(1000, {"total_tokens": 100})
        meter.observe(1010, {"total_tokens": 300_100})
        meter.observe(1010, {"total_tokens": 300_100})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1020)["tokens"], 300_000)
        self.assertEqual(recent_token_usage(meter.snapshot(), 1400)["level"], "unknown")
        meter.observe(1400, {"total_tokens": 500_100})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1400)["level"], "unknown")
        meter.observe(1410, {"total_tokens": 10})
        meter.observe(1420, {"total_tokens": 20})
        self.assertEqual(recent_token_usage(meter.snapshot(), 1420)["tokens"], 10)
        self.assertIsNone(recent_token_usage(meter.snapshot(), 1420)["cached_tokens"])

    def test_transcript_meters_are_agent_local(self):
        first, second = Transcript(), Transcript()
        def event(transcript, timestamp, total):
            transcript.event(timestamp, {"type": "token_count", "info": {
                "total_token_usage": {"total_tokens": total},
            }})
        event(first, "2026-12-11T10:00:00Z", 500_000)
        event(first, "2026-12-11T10:01:00Z", 850_000)
        event(second, "2026-12-11T10:01:00Z", 100_000_000)
        from monitor.common import parse_time
        now = parse_time("2026-12-11T10:01:00Z")
        self.assertEqual(recent_token_usage(first.token_meter.snapshot(), now)["level"], "high")
        self.assertEqual(recent_token_usage(second.token_meter.snapshot(), now)["level"], "unknown")


if __name__ == "__main__":
    unittest.main()
