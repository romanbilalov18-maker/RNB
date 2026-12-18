import unittest
from types import SimpleNamespace

from bot.intelligence.levels.level_08.analyzers.benchmark_alignment import analyze


class Level08MissingEvidenceTests(unittest.TestCase):
    def test_benchmark_alignment_never_falls_back_to_market_return_including_target(self):
        snapshot = SimpleNamespace(
            relative_market_context_available=False,
            relative_market_return=None,
            relative_market_sample_count=0,
            market_return=0.25,
            market_sample_count=200,
            price_change=lambda: 0.30,
        )
        result = analyze(snapshot, SimpleNamespace())
        self.assertEqual(result.score, 0.0)
        self.assertEqual(result.confidence, 0.0)
        self.assertIn("leave_one_out_market_context_not_available", result.warnings)

    def test_benchmark_alignment_uses_only_valid_leave_one_out_context(self):
        snapshot = SimpleNamespace(
            relative_market_context_available=True,
            relative_market_return=0.10,
            relative_market_sample_count=20,
            market_return=0.25,
            market_sample_count=200,
            price_change=lambda: 0.30,
        )
        result = analyze(snapshot, SimpleNamespace())
        self.assertAlmostEqual(result.metrics["relative_return"], 0.20)
        self.assertEqual(result.metrics["benchmark"], "leave_one_out_tradable_RUB_share_universe")
        self.assertGreater(result.confidence, 0.0)


if __name__ == "__main__":
    unittest.main()
