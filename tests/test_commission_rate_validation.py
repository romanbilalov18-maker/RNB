import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from bot.paper_executor import PaperExecutor
from bot.position_sizer import PositionSizer


class TestCommissionRateBounds(unittest.TestCase):
    def test_position_sizer_rejects_commission_at_or_above_one(self):
        for rate in (1.0, 1.01, float("inf"), float("nan"), -0.01):
            with self.subTest(rate=rate):
                with self.assertRaises(ValueError):
                    PositionSizer(commission_rate=rate)

    def test_position_sizer_accepts_zero_and_rates_below_one(self):
        self.assertEqual(PositionSizer(commission_rate=0.0).commission_rate, 0.0)
        self.assertEqual(
            PositionSizer(commission_rate=0.999999).commission_rate,
            0.999999,
        )

    def test_risk_budget_rejects_commission_equal_to_one(self):
        portfolio = SimpleNamespace(commission_rate=1.0, positions={})
        with self.assertRaisesRegex(ValueError, r"commission_rate must be in \[0, 1\)"):
            PaperExecutor._remaining_risk_budget(
                portfolio, total_equity=10_000.0,
                configured_risk_budget_pct=0.01, stop_loss_pct=0.05,
            )

    def test_execute_rejects_invalid_portfolio_commission_before_mutation(self):
        portfolio = SimpleNamespace(
            commission_rate=1.0, positions={}, trades=[], cash=10_000.0
        )
        scan = SimpleNamespace(analyses={}, active_trading_tickers=set())
        with self.assertRaisesRegex(ValueError, r"portfolio commission_rate must be in \[0, 1\)"):
            PaperExecutor().execute(portfolio, scan, as_of=datetime.now(timezone.utc))
        self.assertEqual(portfolio.trades, [])
        self.assertEqual(portfolio.positions, {})


if __name__ == "__main__":
    unittest.main()
