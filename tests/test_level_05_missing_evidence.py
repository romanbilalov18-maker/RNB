import unittest
from types import SimpleNamespace

from bot.intelligence.levels.level_05.level_05_engine import Level5Engine


class Level05MissingEvidenceTests(unittest.TestCase):
    def _context(self):
        l2 = SimpleNamespace(symbol="AAA", score=0.8, confidence=0.9, consistency=0.8, warnings=())
        l3 = SimpleNamespace(symbol="AAA", score=0.7, confidence=0.9, consistency=0.8, warnings=())
        l4 = SimpleNamespace(
            symbol="AAA", score=0.6, confidence=0.9, consistency=0.7,
            pressure_balance=0.65, warnings=(),
        )
        return l2, l3, l4

    def test_unavailable_analyzers_are_excluded_and_remaining_weights_renormalized(self):
        l2, l3, l4 = self._context()
        l2.score = None
        result = Level5Engine().analyze(SimpleNamespace(symbol="AAA"), l2, l3, l4)
        expected_weights = {
            "signal_strength": 0.22 * 0.9,
            "signal_conflict": 0.18 * 0.9,
            "signal_stability": 0.12 * 0.9,
            "reliability": 0.14 * 0.9,
        }
        expected_score = sum(
            result.analyzer_results[name].score * weight
            for name, weight in expected_weights.items()
        ) / sum(expected_weights.values())
        self.assertAlmostEqual(result.score, expected_score)
        self.assertAlmostEqual(
            result.confidence,
            0.9 * sum(Level5Engine.WEIGHTS[name] for name in expected_weights),
        )
        self.assertIn("signal_confirmation", result.metadata["excluded_unavailable_analyzers"])
        self.assertIn("signal_consistency", result.metadata["excluded_unavailable_analyzers"])
        self.assertTrue(result.metadata["score_renormalized_over_available_evidence"])

    def test_no_available_analyzers_returns_zero_score_and_confidence(self):
        l2, l3, l4 = self._context()
        l2.score = l3.score = l4.score = None
        l2.confidence = l3.confidence = l4.confidence = None
        l3.consistency = l4.consistency = None
        l4.pressure_balance = None
        result = Level5Engine().analyze(SimpleNamespace(symbol="AAA"), l2, l3, l4)
        self.assertEqual(result.score, 0.0)
        self.assertEqual(result.confidence, 0.0)
        self.assertEqual(result.metadata["available_analyzer_count"], 0)


if __name__ == "__main__":
    unittest.main()
