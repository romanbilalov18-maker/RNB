import unittest

from bot.intelligence.levels.level_11.level_11_engine import Level11Engine
from bot.intelligence.levels.level_11.models.learning_observation import LearningObservation
from bot.intelligence.levels.level_11.analyzers.weight_adaptation import analyze as analyze_weight_adaptation


class TestLevel11(unittest.TestCase):
    def test_runs_without_history(self):
        result = Level11Engine().analyze("TEST")
        self.assertEqual(result.sample_count, 0)
        self.assertEqual(len(result.analyzer_results), 6)
        self.assertTrue(0.0 <= result.score <= 1.0)
        self.assertTrue(result.warnings)

    def test_learns_from_history(self):
        observations = (
            LearningObservation(0.05, True, {"level_01": 0.8, "level_10": 0.9}, {"momentum": 0.85}, "trend", outcome_horizon_sessions=3),
            LearningObservation(-0.02, False, {"level_01": 0.3, "level_10": 0.4}, {"momentum": 0.35}, "range", outcome_horizon_sessions=3),
            LearningObservation(0.03, True, {"level_01": 0.7, "level_10": 0.8}, {"momentum": 0.75}, "trend", outcome_horizon_sessions=3),
        )
        result = Level11Engine().analyze("TEST", observations)
        self.assertEqual(result.sample_count, 3)
        self.assertGreater(result.learning_confidence, 0.0)
        self.assertTrue(0.0 <= result.score <= 1.0)

    def test_weight_adaptation_confidence_uses_per_feature_sample_count(self):
        observations = tuple(
            LearningObservation(
                outcome_return=0.01 if index == 0 else -0.01,
                correct=index == 0,
                level_scores={"level_01": 0.2 if index == 0 else 0.8} if index < 2 else {},
            )
            for index in range(30)
        )
        result = analyze_weight_adaptation(observations)
        self.assertEqual(result.metrics["sample_count"], 30)
        self.assertEqual(result.metrics["feature_evidence_count"], 1)
        self.assertAlmostEqual(result.confidence, 2 / 30)
        self.assertEqual(result.metrics["proposed_level_weights"], {})

    def test_does_not_create_trade_decision(self):
        result = Level11Engine().analyze("TEST")
        self.assertFalse(hasattr(result, "buy"))
        self.assertFalse(hasattr(result, "sell"))
        self.assertFalse(hasattr(result, "action"))


if __name__ == "__main__":
    unittest.main()
