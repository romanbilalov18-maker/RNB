import unittest

from bot.intelligence.levels.level_11.level_11_engine import Level11Engine
from bot.intelligence.levels.level_11.models.learning_observation import LearningObservation


class Level11LearningTests(unittest.TestCase):
    def test_empty_history_is_explicitly_untrained(self):
        result = Level11Engine().analyze("AAA")
        self.assertEqual(result.sample_count, 0)
        self.assertEqual(result.learning_confidence, 0.0)
        self.assertIn("learning_history_not_available", result.warnings)
        self.assertEqual(result.proposed_level_weights, {})
        self.assertFalse(result.metadata["weights_applied_to_trading"])

    def test_matured_observations_feed_learning_analyzers(self):
        observations = (
            LearningObservation(outcome_return=0.04, correct=True,
                level_scores={"L01": 0.8, "L06": 0.7},
                analyzer_scores={"L01:trend": 0.9, "L06:risk": 0.6}, regime="bullish", outcome_horizon_sessions=3),
            LearningObservation(outcome_return=-0.02, correct=False,
                level_scores={"L01": 0.4, "L06": 0.5},
                analyzer_scores={"L01:trend": 0.3, "L06:risk": 0.7}, regime="bearish", outcome_horizon_sessions=3),
        )
        result = Level11Engine().analyze("AAA", observations)
        self.assertEqual(result.sample_count, 2)
        self.assertAlmostEqual(result.outcome_quality, 0.5)
        self.assertGreater(result.learning_confidence, 0.0)
        self.assertTrue(result.metadata["adaptive_weights_are_proposals"])
        self.assertEqual(result.proposed_level_weights, {})
        self.assertFalse(result.metadata["weights_applied_to_trading"])

    def test_regime_score_measures_outcomes_not_just_regime_count(self):
        observations = (
            LearningObservation(0.02, True, regime="bullish", outcome_horizon_sessions=3),
            LearningObservation(-0.03, False, regime="bullish", outcome_horizon_sessions=3),
            LearningObservation(-0.01, False, regime="bearish", outcome_horizon_sessions=3),
            LearningObservation(-0.02, False, regime="bearish", outcome_horizon_sessions=3),
        )
        result = Level11Engine().analyze("AAA", observations)
        regime = next(item for item in result.analyzer_results if item.analyzer == "regime_adaptation")
        self.assertAlmostEqual(regime.score, 0.25)
        self.assertEqual(regime.metrics["distinct_regimes"], 2)
        self.assertEqual(regime.metrics["per_regime"]["bullish"]["sample_count"], 2)
        self.assertFalse(regime.metrics["adaptation_applied"])

    def test_single_regime_has_explicit_diversity_warning(self):
        observations = (LearningObservation(0.01, True, regime="bullish", outcome_horizon_sessions=3),)
        result = Level11Engine().analyze("AAA", observations)
        regime = next(item for item in result.analyzer_results if item.analyzer == "regime_adaptation")
        self.assertIn("regime_diversity_insufficient", regime.warnings)
        self.assertEqual(regime.confidence, 0.0125)

    def test_learning_score_uses_normalized_weights(self):
        observations = (
            LearningObservation(outcome_return=0.01, correct=True,
                level_scores={"L01": 0.8, "L02": 0.6},
                analyzer_scores={"trend": 0.7}, regime="bullish", outcome_horizon_sessions=3),
        )
        engine = Level11Engine()
        result = engine.analyze("AAA", observations)
        available = [
            (item, weight)
            for item, weight in zip(result.analyzer_results, engine.WEIGHTS)
            if item.confidence > 0.0
        ]
        expected = sum(item.score * weight for item, weight in available) / sum(
            weight for _, weight in available
        )
        self.assertAlmostEqual(result.score, expected)

    def test_proposals_need_enough_samples_and_are_normalized(self):
        observations = tuple(
            LearningObservation(
                outcome_return=0.02 if i >= 15 else -0.01,
                correct=i >= 15,
                level_scores={"L01": 0.9 if i >= 15 else 0.2, "L02": 0.2 if i >= 15 else 0.8},
                analyzer_scores={"trend": 0.9 if i >= 15 else 0.2, "noise": 0.2 if i >= 15 else 0.8},
                regime="bullish" if i >= 15 else "bearish",
                outcome_horizon_sessions=3,
            )
            for i in range(30)
        )
        result = Level11Engine().analyze("AAA", observations)
        self.assertEqual(result.sample_count, 30)
        self.assertTrue(result.proposed_level_weights)
        self.assertTrue(result.proposed_analyzer_weights)
        self.assertAlmostEqual(sum(result.proposed_level_weights.values()), 1.0)
        self.assertAlmostEqual(sum(result.proposed_analyzer_weights.values()), 1.0)
        self.assertGreater(result.proposed_level_weights["L01"], result.proposed_level_weights["L02"])
        self.assertGreater(result.proposed_analyzer_weights["trend"], result.proposed_analyzer_weights["noise"])
        self.assertEqual(result.metadata["proposal_status"], "shadow_proposal_ready")
        self.assertFalse(result.metadata["weights_applied_to_trading"])

    def test_unavailable_analyzers_do_not_pull_down_aggregate_score(self):
        observations = (
            LearningObservation(outcome_return=0.03, correct=True, outcome_horizon_sessions=3),
        )
        result = Level11Engine().analyze("AAA", observations)
        available = [
            (item, weight)
            for item, weight in zip(result.analyzer_results, Level11Engine.WEIGHTS)
            if item.confidence > 0.0
        ]
        expected = sum(item.score * weight for item, weight in available) / sum(
            weight for _, weight in available
        )
        self.assertAlmostEqual(result.score, expected)
        self.assertTrue(result.metadata["aggregation_excludes_zero_confidence"])
        self.assertEqual(result.sample_count, 1)

    def test_no_available_learning_evidence_has_zero_aggregate_confidence(self):
        result = Level11Engine().analyze("AAA")
        self.assertEqual(result.score, 0.0)
        self.assertEqual(result.confidence, 0.0)
        self.assertEqual(result.consistency, 0.0)

    def test_bayesian_confidence_is_exposed_but_not_added_to_trade_score(self):
        observations = tuple(
            LearningObservation(
                outcome_return=0.02 if i >= 15 else -0.01,
                correct=i >= 15,
                outcome_horizon_sessions=3,
            )
            for i in range(30)
        )
        result = Level11Engine().analyze("AAA", observations)
        self.assertIsNotNone(result.bayesian_confidence_result)
        self.assertEqual(result.bayesian_confidence_result.analyzer, "bayesian_confidence")
        self.assertEqual(result.bayesian_confidence_result.metrics["sample_count"], 30)
        self.assertTrue(result.metadata["bayesian_confidence_is_diagnostic_only"])
        self.assertFalse(result.bayesian_confidence_result.metrics["applied_to_trading"])
        self.assertEqual(len(result.analyzer_results), 6)

    def test_no_predictive_signal_does_not_create_weights(self):
        observations = tuple(
            LearningObservation(outcome_return=0.01, correct=(i % 2 == 0),
                level_scores={"L01": 0.5, "L02": 0.5}, analyzer_scores={"trend": 0.5}, outcome_horizon_sessions=3)
            for i in range(30)
        )
        result = Level11Engine().analyze("AAA", observations)
        self.assertEqual(result.proposed_level_weights, {})
        self.assertEqual(result.proposed_analyzer_weights, {})
        self.assertEqual(result.metadata["proposal_status"], "insufficient_predictive_signal")


    def test_only_three_session_forecasts_train_and_trade_feedback_is_diagnostic(self):
        observations = (
            LearningObservation(0.04, True, level_scores={"L01": 0.9}, outcome_horizon_sessions=1),
            LearningObservation(0.03, True, level_scores={"L01": 0.8}, outcome_horizon_sessions=5),
            LearningObservation(0.02, True, level_scores={"L01": 0.7}, outcome_horizon_sessions=3),
            LearningObservation(0.05, True, level_scores={"L01": 0.6}, realized_trade_return=0.05),
        )
        result = Level11Engine().analyze("AAA", observations)
        outcome = next(item for item in result.analyzer_results if item.analyzer == "outcome_quality")
        self.assertEqual(result.sample_count, 1)
        self.assertEqual(result.metadata["forecast_horizon_sessions"], 3)
        self.assertEqual(result.metadata["other_horizon_forecast_observation_count"], 2)
        self.assertEqual(result.metadata["realized_trade_observation_count"], 1)
        self.assertFalse(result.metadata["trade_feedback_used_for_predictive_learning"])
        self.assertEqual(outcome.metrics["sample_count"], 1)
        self.assertEqual(outcome.metrics["realized_trade_count"], 1)
        self.assertEqual(outcome.metrics["forecast_directional_accuracy"], 1.0)

    def test_trade_feedback_alone_cannot_train_l11_or_increase_forecast_sample_count(self):
        observations = tuple(
            LearningObservation(0.01, True, realized_trade_return=0.01)
            for _ in range(25)
        )
        result = Level11Engine().analyze("AAA", observations)
        self.assertEqual(result.sample_count, 0)
        self.assertEqual(result.confidence, 0.0)
        self.assertEqual(result.proposed_level_weights, {})
        self.assertEqual(result.metadata["realized_trade_observation_count"], 25)


if __name__ == "__main__":
    unittest.main()
