import unittest
from datetime import datetime, timezone

from bot.virtual_portfolio import VirtualPortfolio


class TestVirtualPortfolio(unittest.TestCase):
    def test_buy_and_sell_with_commission(self):
        timestamp = datetime.now(timezone.utc)
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001)

        portfolio.buy("TEST", 10, 100, timestamp)
        self.assertAlmostEqual(portfolio.cash, 8_999.0)
        self.assertEqual(portfolio.positions["TEST"].quantity, 10)

        trade = portfolio.sell("TEST", 10, 110, timestamp)
        self.assertAlmostEqual(trade.realized_pnl, 97.9)
        self.assertAlmostEqual(portfolio.realized_pnl, 97.9)
        self.assertEqual(portfolio.positions, {})

    def test_partial_sale_allocates_entry_commission_and_reserve_consistently(self):
        timestamp = datetime(2026, 10, 20, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001, profit_reserve_rate=0.7)

        portfolio.buy("TEST", 10, 100.0, timestamp)
        trade = portfolio.sell("TEST", 4, 110.0, timestamp)

        self.assertEqual(portfolio.positions["TEST"].quantity, 6)
        self.assertAlmostEqual(portfolio.positions["TEST"].average_price, 100.0)
        self.assertAlmostEqual(trade.commission, 0.44)
        self.assertAlmostEqual(trade.realized_pnl, 39.16)
        self.assertAlmostEqual(portfolio.realized_pnl, 39.16)
        self.assertAlmostEqual(portfolio.commissions, 1.44)
        self.assertAlmostEqual(portfolio.protected_cash, 27.412)
        self.assertAlmostEqual(portfolio.cash, 9411.148)
        self.assertAlmostEqual(portfolio.equity({"TEST": 110.0}), 10098.56)
    def test_buy_and_sell_reject_non_finite_or_boolean_prices_without_mutating_state(self):
        invalid_prices = (float("nan"), float("inf"), float("-inf"), True, False, 0, -1)
        for price in invalid_prices:
            with self.subTest(price=price):
                portfolio = VirtualPortfolio(10_000, commission_rate=0.001)
                before = (portfolio.cash, dict(portfolio.positions), list(portfolio.trades), portfolio.commissions)
                with self.assertRaisesRegex(ValueError, "finite positive number"):
                    portfolio.buy("TEST", 1, price, datetime.now(timezone.utc))
                self.assertEqual(
                    (portfolio.cash, portfolio.positions, portfolio.trades, portfolio.commissions),
                    before,
                )

                portfolio.buy("TEST", 1, 100, datetime.now(timezone.utc))
                before_sell = (
                    portfolio.cash,
                    dict(portfolio.positions),
                    list(portfolio.trades),
                    portfolio.commissions,
                    portfolio.realized_pnl,
                )
                with self.assertRaisesRegex(ValueError, "finite positive number"):
                    portfolio.sell("TEST", 1, price, datetime.now(timezone.utc))
                self.assertEqual(
                    (
                        portfolio.cash,
                        portfolio.positions,
                        portfolio.trades,
                        portfolio.commissions,
                        portfolio.realized_pnl,
                    ),
                    before_sell,
                )

    def test_quantity_must_be_a_positive_integer_and_not_bool(self):
        for quantity in (True, False, 1.5, 0, -1):
            with self.subTest(quantity=quantity):
                portfolio = VirtualPortfolio(10_000)
                with self.assertRaisesRegex(ValueError, "positive integer"):
                    portfolio.buy("TEST", quantity, 100, datetime.now(timezone.utc))
                self.assertEqual(portfolio.trades, [])
                self.assertEqual(portfolio.positions, {})

    def test_buy_rejects_insufficient_cash(self):
        portfolio = VirtualPortfolio(100)
        with self.assertRaises(ValueError):
            portfolio.buy("TEST", 2, 100, datetime.now(timezone.utc))

    def test_buy_cannot_spend_protected_profit_reserve(self):
        portfolio = VirtualPortfolio(
            initial_balance=1_000,
            commission_rate=0.001,
            cash=100.0,
            protected_cash=500.0,
        )

        with self.assertRaisesRegex(ValueError, "insufficient virtual cash"):
            portfolio.buy("TEST", 2, 50.0, datetime.now(timezone.utc))

        self.assertAlmostEqual(portfolio.cash, 100.0)
        self.assertAlmostEqual(portfolio.protected_cash, 500.0)
        self.assertEqual(portfolio.positions, {})
        self.assertEqual(portfolio.trades, [])

    def test_sell_rejects_missing_position(self):
        portfolio = VirtualPortfolio(10_000)
        with self.assertRaises(ValueError):
            portfolio.sell("TEST", 1, 100, datetime.now(timezone.utc))

    def test_equity_uses_current_market_prices(self):
        portfolio = VirtualPortfolio(10_000)
        timestamp = datetime.now(timezone.utc)
        portfolio.buy("TEST", 10, 100, timestamp)

        equity = portfolio.equity({"TEST": 120})
        self.assertAlmostEqual(equity, 10_199.5)

    def test_partial_equity_excludes_unpriced_positions_without_fabricating_price(self):
        portfolio = VirtualPortfolio(10_000)
        timestamp = datetime.now(timezone.utc)
        portfolio.buy("PRICED", 2, 100, timestamp)
        portfolio.buy("UNPRICED", 3, 50, timestamp)

        value, missing = portfolio.equity_with_available_prices({"PRICED": 120})

        self.assertAlmostEqual(value, portfolio.cash + 240)
        self.assertEqual(missing, ("UNPRICED",))
        with self.assertRaisesRegex(ValueError, "UNPRICED"):
            portfolio.equity({"PRICED": 120})

    def test_statistics_counts_trades_and_drawdown(self):
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001)
        timestamp = datetime.now(timezone.utc)
        portfolio.buy("TEST", 10, 100, timestamp)
        portfolio.sell("TEST", 10, 110, timestamp)

        stats = portfolio.statistics(
            current_equity=10_097.9,
            equity_history=[10_000.0, 9_500.0, 10_097.9],
        )

        self.assertEqual(stats.total_trades, 2)
        self.assertEqual(stats.buy_trades, 1)
        self.assertEqual(stats.sell_trades, 1)
        self.assertEqual(stats.profitable_trades, 1)
        self.assertEqual(stats.losing_trades, 0)
        self.assertAlmostEqual(stats.win_rate_pct, 100.0)
        self.assertAlmostEqual(stats.best_realized_trade, 97.9)
        self.assertAlmostEqual(stats.worst_realized_trade, 97.9)
        self.assertAlmostEqual(stats.average_profitable_trade, 97.9)
        self.assertAlmostEqual(stats.average_losing_trade, 0.0)
        self.assertAlmostEqual(stats.gross_profit, 97.9)
        self.assertAlmostEqual(stats.gross_loss, 0.0)
        self.assertIsNone(stats.profit_factor)
        self.assertAlmostEqual(stats.expectancy_per_exit, 97.9)
        self.assertAlmostEqual(stats.max_drawdown, 500.0)
        self.assertAlmostEqual(stats.max_drawdown_pct, 5.0)

    def test_position_performance_uses_recorded_entry_fee_when_commission_rate_changes(self):
        timestamp = datetime(2026, 11, 12, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001)
        portfolio.buy("TEST", 10, 100.0, timestamp)
        portfolio.commission_rate = 0.002

        performance = portfolio.position_performance({"TEST": 110.0})[0]

        self.assertAlmostEqual(performance.estimated_sell_commission, 2.2)
        self.assertAlmostEqual(performance.net_if_sold_now, 96.8)

    def test_position_performance_includes_exit_commission(self):
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001)
        timestamp = datetime.now(timezone.utc)
        portfolio.buy("TEST", 10, 100, timestamp)

        performance = portfolio.position_performance({"TEST": 110})[0]

        self.assertAlmostEqual(performance.invested_value, 1_000.0)
        self.assertAlmostEqual(performance.current_value, 1_100.0)
        self.assertAlmostEqual(performance.unrealized_pnl, 100.0)
        self.assertAlmostEqual(performance.unrealized_return_pct, 10.0)
        self.assertAlmostEqual(performance.estimated_sell_commission, 1.1)
        self.assertAlmostEqual(performance.net_if_sold_now, 97.9)
        self.assertAlmostEqual(performance.net_return_pct_if_sold_now, 9.79)


    def test_rejects_corrupt_non_finite_or_negative_persisted_account_state(self):
        invalid_states = (
            {"cash": float("nan")},
            {"cash": float("inf")},
            {"cash": -1.0},
            {"realized_pnl": float("nan")},
            {"commissions": float("inf")},
            {"commissions": -0.01},
            {"protected_cash": float("inf")},
            {"protected_cash": True},
            {"profit_reserve_rate": True},
        )
        for state in invalid_states:
            with self.subTest(state=state):
                with self.assertRaises(ValueError):
                    VirtualPortfolio(10_000, **state)

    def test_rejects_boolean_balance_and_commission_configuration(self):
        with self.assertRaises(ValueError):
            VirtualPortfolio(True)
        with self.assertRaises(ValueError):
            VirtualPortfolio(10_000, commission_rate=True)

    def test_commission_rate_must_be_below_one(self):
        for rate in (-0.01, 1.0, 1.01):
            with self.subTest(rate=rate):
                with self.assertRaisesRegex(ValueError, "commission_rate must be in"):
                    VirtualPortfolio(10_000, commission_rate=rate)
        for rate in (float("inf"), float("nan")):
            with self.subTest(rate=rate):
                with self.assertRaisesRegex(ValueError, "commission_rate must be a finite number"):
                    VirtualPortfolio(10_000, commission_rate=rate)
        self.assertEqual(VirtualPortfolio(10_000, commission_rate=0.0).commission_rate, 0.0)
        self.assertEqual(VirtualPortfolio(10_000, commission_rate=0.999999).commission_rate, 0.999999)


    def test_expectancy_and_profit_factor_aggregate_partial_exits_by_episode(self):
        timestamp = datetime(2026, 10, 20, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(
            10_000, commission_rate=0.001, profit_reserve_rate=0.0
        )
        portfolio.buy("TEST", 10, 100.0, timestamp)
        first_exit = portfolio.sell("TEST", 4, 110.0, timestamp)
        second_exit = portfolio.sell("TEST", 6, 90.0, timestamp)

        stats = portfolio.statistics(current_equity=9_978.02)

        self.assertAlmostEqual(first_exit.realized_pnl, 39.16)
        self.assertAlmostEqual(second_exit.realized_pnl, -61.14)
        self.assertEqual(stats.gross_profit, 0.0)
        self.assertAlmostEqual(stats.gross_loss, 21.98)
        self.assertEqual(stats.profit_factor, 0.0)
        self.assertAlmostEqual(stats.expectancy_per_exit, -21.98)
        self.assertEqual(stats.profitable_trades, 0)
        self.assertEqual(stats.losing_trades, 1)

    def test_open_partial_episode_is_not_counted_until_fully_closed(self):
        timestamp = datetime(2026, 10, 20, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001, profit_reserve_rate=0.0)
        portfolio.buy("TEST", 10, 100.0, timestamp)
        portfolio.sell("TEST", 4, 110.0, timestamp)
        partial_stats = portfolio.statistics(current_equity=10_000.0)
        self.assertEqual(partial_stats.profitable_trades, 0)
        self.assertEqual(partial_stats.losing_trades, 0)
        self.assertEqual(partial_stats.expectancy_per_exit, 0.0)
        portfolio.sell("TEST", 6, 90.0, timestamp)
        closed_stats = portfolio.statistics(current_equity=9_978.02)
        self.assertEqual(closed_stats.profitable_trades, 0)
        self.assertEqual(closed_stats.losing_trades, 1)
        self.assertAlmostEqual(closed_stats.expectancy_per_exit, -21.98)

    def test_averaging_into_legacy_position_does_not_invent_historical_entry_fee(self):
        timestamp = datetime(2026, 11, 12, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001)
        portfolio.buy("LEGACY", 5, 100.0, timestamp)
        position = portfolio.positions["LEGACY"]
        position.entry_commission_per_share = None
        position.trade_episode_id = None
        portfolio.buy("LEGACY", 5, 110.0, timestamp)
        self.assertIsNone(position.entry_commission_per_share)
        trade = portfolio.sell("LEGACY", 10, 120.0, timestamp)
        self.assertIsNone(trade.entry_commission)

    def test_accounting_reconciliation_matches_after_multiple_partial_sells_and_reserve_transfers(self):
        timestamp = datetime(2026, 11, 12, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001, profit_reserve_rate=0.7)
        portfolio.buy("TEST", 10, 100.0, timestamp)
        portfolio.sell("TEST", 4, 110.0, timestamp)
        portfolio.sell("TEST", 2, 105.0, timestamp)

        result = portfolio.accounting_reconciliation({"TEST": 108.0})

        self.assertEqual(result["equity"]["status"], "matched")
        self.assertAlmostEqual(result["equity"]["difference"], 0.0, places=8)
        self.assertEqual(result["commissions"]["status"], "matched")
        self.assertEqual(result["protected_reserve"]["status"], "matched")
        self.assertAlmostEqual(result["protected_reserve"]["actual"], portfolio.protected_cash)

    def test_accounting_reconciliation_withholds_equity_when_open_entry_fee_basis_is_missing(self):
        timestamp = datetime(2026, 11, 12, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001)
        portfolio.buy("LEGACY", 5, 100.0, timestamp)
        portfolio.positions["LEGACY"].entry_commission_per_share = None

        result = portfolio.accounting_reconciliation({"LEGACY": 110.0})

        self.assertEqual(result["equity"]["status"], "unavailable")
        self.assertIsNone(result["equity"]["expected"])
        self.assertEqual(result["equity"]["missing_entry_fee_basis"], ["LEGACY"])

    def test_accounting_reconciliation_withholds_equity_when_market_mark_is_missing(self):
        timestamp = datetime(2026, 11, 12, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000)
        portfolio.buy("UNPRICED", 2, 100.0, timestamp)

        result = portfolio.accounting_reconciliation({})

        self.assertEqual(result["equity"]["status"], "unavailable")
        self.assertEqual(result["equity"]["missing_market_prices"], ["UNPRICED"])
        self.assertIsNone(result["equity"]["actual"])

    def test_accounting_reconciliation_detects_commission_and_reserve_ledger_mismatch(self):
        timestamp = datetime(2026, 11, 12, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001)
        portfolio.buy("TEST", 2, 100.0, timestamp)
        portfolio.sell("TEST", 2, 110.0, timestamp)
        portfolio.commissions += 0.5
        portfolio.protected_cash += 1.0

        result = portfolio.accounting_reconciliation({})

        self.assertEqual(result["commissions"]["status"], "mismatch")
        self.assertAlmostEqual(result["commissions"]["difference"], -0.5)
        self.assertEqual(result["protected_reserve"]["status"], "mismatch")
        self.assertAlmostEqual(result["protected_reserve"]["difference"], 1.0)

    def test_accounting_reconciliation_marks_legacy_reserve_ledger_unavailable(self):
        timestamp = datetime(2026, 11, 12, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000)
        portfolio.buy("LEGACY", 1, 100.0, timestamp)
        trade = portfolio.sell("LEGACY", 1, 110.0, timestamp)
        from dataclasses import replace
        portfolio.trades[-1] = replace(trade, reserve_transfer=None)

        result = portfolio.accounting_reconciliation({})

        self.assertEqual(result["protected_reserve"]["status"], "unavailable")

    def test_closed_episode_ids_excludes_still_open_partial_positions(self):
        timestamp = datetime(2026, 11, 12, tzinfo=timezone.utc)
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001)
        portfolio.buy("OPEN", 10, 100.0, timestamp)
        open_id = portfolio.positions["OPEN"].trade_episode_id
        portfolio.sell("OPEN", 4, 110.0, timestamp)
        self.assertEqual(portfolio.closed_trade_episode_ids(), set())
        portfolio.sell("OPEN", 6, 110.0, timestamp)
        self.assertEqual(portfolio.closed_trade_episode_ids(), {open_id})

    def test_expectancy_is_zero_without_closed_positions(self):
        stats = VirtualPortfolio(10_000).statistics(current_equity=10_000)
        self.assertEqual(stats.expectancy_per_exit, 0.0)
        self.assertEqual(stats.gross_profit, 0.0)
        self.assertEqual(stats.gross_loss, 0.0)
        self.assertIsNone(stats.profit_factor)


if __name__ == "__main__":
    unittest.main()
