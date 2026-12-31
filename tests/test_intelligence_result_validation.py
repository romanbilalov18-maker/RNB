import math
import unittest
from types import SimpleNamespace

from bot.intelligence.pipeline.intelligence_result import IntelligenceResult


class IntelligenceResultValidationTests(unittest.TestCase):
    @staticmethod
    def make_result(**overrides):
        values = {
            "symbol": "AAA",
            **{f"level_{index:02d}": SimpleNamespace() for index in range(1, 16)},
            "overall_score": 0.7,
            "overall_confidence": 0.8,
            "overall_consistency": 0.75,
        }
        values.update(overrides)
        return IntelligenceResult(**values)

    def test_rejects_non_finite_aggregate_metrics(self):
        for metric in ("overall_score", "overall_confidence", "overall_consistency"):
            for value in (math.nan, math.inf, -math.inf):
                with self.subTest(metric=metric, value=value):
                    with self.assertRaises(ValueError):
                        self.make_result(**{metric: value})

    def test_rejects_boolean_aggregate_metrics(self):
        for metric in ("overall_score", "overall_confidence", "overall_consistency"):
            with self.subTest(metric=metric):
                with self.assertRaises(ValueError):
                    self.make_result(**{metric: True})

    def test_accepts_finite_metrics_in_range(self):
        result = self.make_result()
        self.assertEqual(result.overall_score, 0.7)
        self.assertEqual(result.overall_confidence, 0.8)
        self.assertEqual(result.overall_consistency, 0.75)


if __name__ == "__main__":
    unittest.main()
