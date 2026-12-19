import unittest

from bot.main import _run_drawdown_pct, _should_run_another_cycle


class MainCycleTimingTests(unittest.TestCase):
    def test_does_not_start_another_cycle_when_less_than_one_interval_remains(self):
        self.assertFalse(_should_run_another_cycle(299.0, 5.0))

    def test_does_not_start_another_cycle_at_exact_interval_boundary(self):
        self.assertFalse(_should_run_another_cycle(300.0, 5.0))

    def test_allows_another_cycle_when_more_than_one_interval_remains(self):
        self.assertTrue(_should_run_another_cycle(301.0, 5.0))

    def test_supports_different_cycle_intervals(self):
        self.assertFalse(_should_run_another_cycle(599.0, 10.0))
        self.assertTrue(_should_run_another_cycle(601.0, 10.0))

    def test_run_drawdown_uses_starting_equity(self):
        self.assertAlmostEqual(_run_drawdown_pct(10000.0, 9000.0), 10.0)

    def test_run_drawdown_is_zero_for_positive_price_move(self):
        self.assertEqual(_run_drawdown_pct(10000.0, 10500.0), 0.0)

    def test_run_drawdown_is_unavailable_without_complete_baseline(self):
        self.assertIsNone(_run_drawdown_pct(None, 9000.0))


if __name__ == "__main__":
    unittest.main()
