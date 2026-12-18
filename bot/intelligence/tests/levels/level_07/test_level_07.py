import unittest
from dataclasses import replace
from bot.intelligence.core.models.market_snapshot import MarketSnapshot
from bot.intelligence.pipeline.intelligence_pipeline import IntelligencePipeline
from bot.intelligence.levels.level_07.level_07_engine import Level7Engine
from bot.intelligence.levels.level_07.analyzers.regime_transition import analyze as analyze_regime_transition


class TestLevel7(unittest.TestCase):
    def setUp(self):
        s = MarketSnapshot("TEST", 105.0, 100.0, 1500.0, 1000.0, 0.02, 0.03, 0.8)
        pipeline_result = IntelligencePipeline().analyze(s)
        self.snapshot, self.l3, self.l4, self.l5, self.l6 = (
            s, pipeline_result.level_03, pipeline_result.level_04,
            pipeline_result.level_05, pipeline_result.level_06,
        )

    def test_all_six_analyzers_run(self):
        result = Level7Engine().analyze(self.snapshot, self.l3, self.l4, self.l5, self.l6)
        self.assertEqual(len(result.analyzer_results), 6)
        self.assertTrue(0.0 <= result.score <= 1.0)
        self.assertTrue(0.0 <= result.confidence <= 1.0)

    def test_dynamic_scores_are_bounded(self):
        result = Level7Engine().analyze(self.snapshot, self.l3, self.l4, self.l5, self.l6)
        for value in (result.momentum_acceleration, result.trend_persistence, result.movement_exhaustion, result.regime_transition, result.temporal_anomaly, result.dynamic_stability):
            self.assertTrue(0.0 <= value <= 1.0)

    def test_high_volatility_raises_exhaustion(self):
        normal = Level7Engine().analyze(self.snapshot, self.l3, self.l4, self.l5, self.l6)
        high = MarketSnapshot("TEST", 105.0, 100.0, 1500.0, 1000.0, 0.10, 0.03, 0.8)
        high_result = Level7Engine().analyze(high, self.l3, self.l4, self.l5, self.l6)
        self.assertGreater(high_result.movement_exhaustion, normal.movement_exhaustion)

    def test_does_not_mutate_inputs(self):
        before = (self.l3, self.l4, self.l5, self.l6)
        Level7Engine().analyze(self.snapshot, *before)
        self.assertEqual(before, (self.l3, self.l4, self.l5, self.l6))

    def test_upstream_symbol_mismatch_disables_aggregate(self):
        result = Level7Engine().analyze(self.snapshot, replace(self.l3, symbol="OTHER"), self.l4, self.l5, self.l6)
        self.assertEqual(result.score, 0.0)
        self.assertEqual(result.confidence, 0.0)
        self.assertIn("level3_symbol_mismatch", result.warnings)
        self.assertFalse(result.metadata["cross_level_context_valid"])

    def test_non_finite_historical_returns_are_filtered_and_reported(self):
        snapshot = replace(self.snapshot, historical_returns=[0.01, 0.02, float("nan"), 0.03, 0.01, 0.02, 0.01, 0.03, 0.01])
        result = Level7Engine().analyze(snapshot, self.l3, self.l4, self.l5, self.l6)
        self.assertIn("historical_returns_invalid_observations", result.warnings)
        self.assertTrue(0.0 <= result.momentum_acceleration <= 1.0)

    def test_zero_momentum_does_not_claim_regime_transition(self):
        snapshot = replace(self.snapshot, momentum=0.0)
        result = analyze_regime_transition(snapshot, self.l3)
        self.assertEqual(result.confidence, 0.0)
        self.assertIn("regime_direction_ambiguous", result.warnings)

    def test_missing_volume_baseline_is_unavailable(self):
        snapshot = replace(self.snapshot, average_volume=0.0)
        result = Level7Engine().analyze(snapshot, self.l3, self.l4, self.l5, self.l6)
        self.assertEqual(result.analyzer_results["temporal_anomaly"].confidence, 0.0)
        self.assertIn("historical_volume_not_available", result.warnings)


if __name__ == "__main__":
    unittest.main()
