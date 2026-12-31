import unittest

from bot.intelligence.levels.level_10.models.level_10_result import Level10Result


METRIC_FIELDS = (
    "score",
    "confidence",
    "consistency",
    "conviction",
    "cross_level_agreement",
    "confidence_quality",
    "risk_adjusted_conviction",
    "warning_impact",
    "decision_readiness",
)


def make_result(**overrides):
    values = {name: 0.5 for name in METRIC_FIELDS}
    values.update(overrides)
    return Level10Result(symbol="AAA", **values)


class Level10ResultValidationTests(unittest.TestCase):
    def test_rejects_non_finite_metrics(self):
        for field in METRIC_FIELDS:
            for value in (float("nan"), float("inf"), float("-inf")):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError):
                        make_result(**{field: value})

    def test_rejects_boolean_and_non_numeric_metrics(self):
        for field in METRIC_FIELDS:
            for value in (True, False, "0.5", None):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError):
                        make_result(**{field: value})

    def test_rejects_metrics_outside_unit_interval(self):
        for field in METRIC_FIELDS:
            for value in (-0.01, 1.01):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError):
                        make_result(**{field: value})

    def test_accepts_valid_boundary_metrics(self):
        result = make_result(score=0.0, confidence=1.0)
        self.assertEqual(result.score, 0.0)
        self.assertEqual(result.confidence, 1.0)


if __name__ == "__main__":
    unittest.main()
