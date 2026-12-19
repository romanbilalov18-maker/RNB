import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bot.intelligence.core.models.analysis_result import AnalyzerResult
from bot.intelligence.levels.level_08.level_08_engine import Level8Engine


class Level08RelativeWeightTests(unittest.TestCase):
    def test_duplicate_market_benchmark_is_diagnostic_not_double_weighted(self):
        snapshot = SimpleNamespace(symbol="TEST")
        level3 = SimpleNamespace(symbol="TEST")
        level4 = SimpleNamespace(symbol="TEST")
        level7 = SimpleNamespace(symbol="TEST")

        results = {
            "market_relative_strength": AnalyzerResult("market_relative_strength", 1.0, 1.0),
            "sector_relative_strength": AnalyzerResult("sector_relative_strength", 0.0, 1.0),
            "peer_context": AnalyzerResult("peer_context", 0.0, 1.0),
            "cross_asset_context": AnalyzerResult("cross_asset_context", 0.0, 1.0),
            "benchmark_alignment": AnalyzerResult("benchmark_alignment", 0.0, 1.0),
            "relative_consistency": AnalyzerResult("relative_consistency", 0.0, 1.0),
        }

        with (
            patch("bot.intelligence.levels.level_08.level_08_engine.market_relative_strength.analyze", return_value=results["market_relative_strength"]),
            patch("bot.intelligence.levels.level_08.level_08_engine.sector_relative_strength.analyze", return_value=results["sector_relative_strength"]),
            patch("bot.intelligence.levels.level_08.level_08_engine.peer_context.analyze", return_value=results["peer_context"]),
            patch("bot.intelligence.levels.level_08.level_08_engine.cross_asset_context.analyze", return_value=results["cross_asset_context"]),
            patch("bot.intelligence.levels.level_08.level_08_engine.benchmark_alignment.analyze", return_value=results["benchmark_alignment"]),
            patch("bot.intelligence.levels.level_08.level_08_engine.relative_consistency.analyze", return_value=results["relative_consistency"]),
        ):
            result = Level8Engine().analyze(snapshot, level3, level4, level7)

        self.assertAlmostEqual(result.score, 0.38 / 0.84)
        self.assertEqual(result.analyzer_results["benchmark_alignment"], results["benchmark_alignment"])
        self.assertFalse(result.metadata["benchmark_alignment_in_aggregate"])
        self.assertNotIn("benchmark_alignment", Level8Engine.WEIGHTS)


if __name__ == "__main__":
    unittest.main()
