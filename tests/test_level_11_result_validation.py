import math
import unittest

from bot.intelligence.levels.level_11.models.level_11_result import Level11Result


class Level11ResultValidationTests(unittest.TestCase):
    @staticmethod
    def make_result(**overrides):
        values = {
            "symbol": "AAA",
            "score": 0.5,
            "confidence": 0.5,
            "consistency": 0.5,
            "outcome_quality": 0.5,
            "level_effectiveness": 0.5,
            "analyzer_effectiveness": 0.5,
            "regime_adaptation": 0.5,
            "weight_adaptation": 0.5,
            "learning_confidence": 0.5,
            "sample_count": 10,
        }
        values.update(overrides)
        return Level11Result(**values)

    def test_rejects_non_finite_learning_metrics(self):
        for metric in (
            "score", "confidence", "consistency", "outcome_quality",
            "level_effectiveness", "analyzer_effectiveness",
            "regime_adaptation", "weight_adaptation", "learning_confidence",
        ):
            for value in (math.nan, math.inf, -math.inf):
                with self.subTest(metric=metric, value=value):
                    with self.assertRaises(ValueError):
                        self.make_result(**{metric: value})

    def test_rejects_boolean_learning_metrics(self):
        for metric in (
            "score", "confidence", "consistency", "outcome_quality",
            "level_effectiveness", "analyzer_effectiveness",
            "regime_adaptation", "weight_adaptation", "learning_confidence",
        ):
            with self.subTest(metric=metric):
                with self.assertRaises(ValueError):
                    self.make_result(**{metric: True})

    def test_rejects_boolean_or_non_integer_sample_count(self):
        for value in (True, 1.5, "10"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.make_result(sample_count=value)

    def test_accepts_valid_learning_result(self):
        self.assertEqual(self.make_result().sample_count, 10)


if __name__ == "__main__":
    unittest.main()
