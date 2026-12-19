import csv
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from bot.historical_portfolio_backtest import (
    _build_open_position_report, _equal_weight_buy_and_hold_baseline,
    _risk_adjusted_metrics_diagnostic,
    load_dataset, run_scenario_comparison, run_learning_feedback_comparison,
)
from unittest.mock import patch
from bot.virtual_portfolio import VirtualPortfolio


class HistoricalPortfolioDatasetTests(unittest.TestCase):
    def test_equal_weight_buy_and_hold_baseline_is_independent_of_trade_stack(self):
        bars_a = (
            SimpleNamespace(time=datetime(2025, 1, 1, tzinfo=timezone.utc), close=100.0),
            SimpleNamespace(time=datetime(2025, 1, 2, tzinfo=timezone.utc), close=110.0),
        )
        bars_b = (
            SimpleNamespace(time=datetime(2025, 1, 1, tzinfo=timezone.utc), close=50.0),
            SimpleNamespace(time=datetime(2025, 1, 2, tzinfo=timezone.utc), close=40.0),
        )
        baseline = _equal_weight_buy_and_hold_baseline(
            {"AAA": list(bars_a), "BBB": list(bars_b)},
            10000.0,
        )
        self.assertTrue(baseline["available"])
        self.assertEqual(baseline["symbols"], 2)
        self.assertAlmostEqual(baseline["final_equity"], 9500.0)
        self.assertAlmostEqual(baseline["total_return_pct"], -5.0)
        self.assertGreater(baseline["max_drawdown_pct"], 0.0)

    def test_scenario_comparison_runs_fixed_and_r_multiple_targets_with_cooldowns(self):
        fake_report = {
            "dataset": {"symbols": 35, "candle_rows": 5899},
            "portfolio": {
                "final_equity": 100_100.0, "total_return_pct": 0.1,
                "realized_pnl": 100.0, "commissions": 20.0,
                "max_drawdown": 50.0, "max_drawdown_pct": 0.05,
                "total_trades": 4, "buy_trades": 2, "sell_trades": 2,
                "protected_cash": 70.0, "open_positions": 0, "warnings": [],
            },
            "trades": [
                {"side": "SELL", "realized_pnl": 60.0},
                {"side": "SELL", "realized_pnl": 40.0},
            ],
        }
        with patch(
            "bot.historical_portfolio_backtest.run_replay",
            return_value=fake_report,
        ) as replay:
            comparison = run_scenario_comparison(Path("unused.csv"))

        self.assertEqual(comparison["scenario_count"], 40)
        self.assertEqual(comparison["exit_scenario_count"], 10)
        self.assertEqual(comparison["minimum_net_return_thresholds_percent"], [0.0, 0.025, 0.05, 0.075])
        self.assertFalse(comparison["live_orders_submitted"])
        self.assertEqual(replay.call_count, 40)
        self.assertEqual(
            {call.kwargs["minimum_net_return_percent"] for call in replay.call_args_list},
            {0.0, 0.025, 0.05, 0.075},
        )
        self.assertEqual(
            {row["take_profit_percent"] for row in comparison["scenarios"] if row["take_profit_r_multiple"] is None},
            {0.15, 0.5, 1.0},
        )
        self.assertEqual(
            {row["take_profit_r_multiple"] for row in comparison["scenarios"] if row["take_profit_r_multiple"] is not None},
            {1.0, 1.5},
        )
        self.assertEqual(
            {row["reentry_cooldown_sessions"] for row in comparison["scenarios"]},
            {0, 3},
        )
        self.assertTrue(all(row["win_rate_pct"] == 100.0 for row in comparison["scenarios"]))
        self.assertEqual(
            {row["minimum_net_return_percent"] for row in comparison["scenarios"]},
            {0.0, 0.025, 0.05, 0.075},
        )
        self.assertTrue(all("_net" in row["name"] for row in comparison["scenarios"]))


    def _write_dataset(self, root: Path, *, data_source="T-Invest API", duplicate=False):
        csv_path = root / "history.csv"
        rows = [
            ["2025-01-02T10:00:00+03:00", "AAA", "100", "105", "99", "103", "1000"],
        ]
        if duplicate:
            rows.append(rows[0])
        with csv_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["timestamp", "symbol", "open", "high", "low", "close", "volume"])
            writer.writerows(rows)
        coverage = {
            "data_source": data_source,
            "instrument_records": [{
                "ticker": "AAA",
                "uid": "uid-aaa",
                "figi": "figi-aaa",
                "lot": 10,
                "exchange": "MOEX",
                "catalog_snapshot_status": "present_in_current_TInvest_shares_catalog",
            }],
        }
        manifest = {
            "data_source": data_source,
            "data_integrity_status": "duplicates_detected" if duplicate else "unique_symbol_timestamps",
            "candle_completion_status": "verified_completed_only",
            "row_count": len(rows),
            "unique_symbol_timestamp_count": 1,
            "duplicate_symbol_timestamp_count": len(rows) - 1,
            "symbol_count": 1,
            "symbols": {
                "AAA": {
                    "rows": len(rows),
                    "start": rows[0][0],
                    "end": rows[-1][0],
                }
            },
            "sample_start": rows[0][0],
            "sample_end": rows[-1][0],
            "selection_method": "current LiveMarketRunner scanner universe",
        }
        csv_path.with_suffix(".csv.coverage.json").write_text(
            json.dumps(coverage), encoding="utf-8"
        )
        csv_path.with_suffix(".csv.manifest.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )
        return csv_path

    def test_loads_real_tinvest_ohlcv_and_broker_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp))
            candles, metadata, manifest = load_dataset(path)
        self.assertEqual(len(candles["AAA"]), 1)
        self.assertEqual(candles["AAA"][0].open, 100.0)
        self.assertEqual(candles["AAA"][0].close, 103.0)
        self.assertIs(candles["AAA"][0].is_complete, True)
        self.assertEqual(metadata["AAA"]["lot"], 10)
        self.assertEqual(manifest["data_source"], "T-Invest API")


    def test_rejects_dataset_without_verified_completed_candle_provenance(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp))
            manifest_path = path.with_suffix(".csv.manifest.json")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest.pop("candle_completion_status")
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "verified completed daily candles"):
                load_dataset(path)

    def test_rejects_non_tinvest_data_source(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp), data_source="synthetic")
            with self.assertRaisesRegex(ValueError, "only datasets marked as T-Invest API"):
                load_dataset(path)

    def test_rejects_duplicate_ticker_timestamp_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp), duplicate=True)
            with self.assertRaisesRegex(ValueError, "duplicate symbol/timestamp"):
                load_dataset(path)

    def test_rejects_missing_historical_instrument_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp))
            coverage_path = path.with_suffix(".csv.coverage.json")
            coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
            coverage["instrument_records"] = []
            coverage_path.write_text(json.dumps(coverage), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "no matching current T-Invest catalog metadata"):
                load_dataset(path)

    def test_load_dataset_can_filter_to_fixed_ticker_universe(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp))
            candles, metadata, _ = load_dataset(path, tickers={" aaa "})
        self.assertEqual(set(candles), {"AAA"})
        self.assertIn("AAA", metadata)

    def test_fixed_ticker_universe_fails_if_symbol_is_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp))
            with self.assertRaisesRegex(ValueError, "absent from T-Invest dataset: BBB"):
                load_dataset(path, tickers={"AAA", "BBB"})

    def test_fixed_ticker_universe_rejects_empty_filter(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp))
            with self.assertRaisesRegex(ValueError, "at least one non-empty symbol"):
                load_dataset(path, tickers=set())

    def test_open_position_report_marks_missing_final_quotes_as_unknown(self):
        portfolio = VirtualPortfolio(10_000, commission_rate=0.001)
        portfolio.buy("AAA", 2, 100, "2025-01-02T10:00:00+00:00")
        portfolio.buy("BBB", 3, 50, "2025-01-02T10:00:00+00:00")

        details, summary = _build_open_position_report(
            portfolio,
            {"AAA": 110.0},
            [],
        )

        by_ticker = {item["ticker"]: item for item in details}
        self.assertEqual(by_ticker["AAA"]["valuation_status"], "PRICED")
        self.assertEqual(by_ticker["AAA"]["market_value"], 220.0)
        self.assertEqual(by_ticker["BBB"]["valuation_status"], "MISSING_FINAL_QUOTE")
        self.assertIsNone(by_ticker["BBB"]["market_price"])
        self.assertIsNone(by_ticker["BBB"]["market_value"])
        self.assertIsNone(by_ticker["BBB"]["estimated_net_if_sold_now"])
        self.assertFalse(summary["valuation_complete"])
        self.assertEqual(summary["priced_positions"], 1)
        self.assertEqual(summary["unpriced_positions"], 1)
        self.assertEqual(summary["missing_final_quote_tickers"], ["BBB"])

    def test_open_position_report_summarizes_historical_missing_quote_cycles(self):
        from types import SimpleNamespace

        portfolio = VirtualPortfolio(10_000)
        portfolio.buy("AAA", 1, 100, "2025-01-02T10:00:00+00:00")
        curve = [
            SimpleNamespace(unpriced_tickers=("AAA", "BBB")),
            SimpleNamespace(unpriced_tickers=()),
            SimpleNamespace(unpriced_tickers=("BBB",)),
        ]

        _, summary = _build_open_position_report(portfolio, {"AAA": 101.0}, curve)

        self.assertEqual(summary["incomplete_mark_to_market_cycles"], 2)
        self.assertEqual(
            summary["unpriced_ticker_cycle_counts"],
            {"AAA": 1, "BBB": 2},
        )


    def test_learning_feedback_comparison_runs_paired_modes_with_identical_settings(self):
        base = {
            "dataset": {"symbols": 2, "candle_rows": 100, "start": "2025-01-01"},
            "portfolio": {
                "final_equity": 100_100.0, "total_return_pct": 0.1,
                "realized_pnl": 100.0, "commissions": 20.0,
                "max_drawdown": 50.0, "max_drawdown_pct": 0.05,
                "total_trades": 4, "buy_trades": 2, "sell_trades": 2,
                "protected_cash": 70.0, "spendable_cash": 90_000.0,
                "open_positions": 0, "warnings": [],
            },
        }
        learning = {
            **base,
            "portfolio": {**base["portfolio"], "final_equity": 100_250.0,
                          "total_return_pct": 0.25, "total_trades": 5},
        }
        with patch(
            "bot.historical_portfolio_backtest.run_replay",
            side_effect=[base, learning],
        ) as replay:
            comparison = run_learning_feedback_comparison(
                Path("same.csv"), initial_balance=100_000,
                commission_rate=0.001, estimated_slippage_bps=2.0,
                fallback_spread_percent=0.03, tickers={"AAA", "BBB"},
            )

        self.assertEqual(replay.call_count, 2)
        self.assertFalse(replay.call_args_list[0].kwargs["enable_learning_feedback"])
        self.assertTrue(replay.call_args_list[1].kwargs["enable_learning_feedback"])
        first = dict(replay.call_args_list[0].kwargs)
        second = dict(replay.call_args_list[1].kwargs)
        first.pop("enable_learning_feedback")
        second.pop("enable_learning_feedback")
        self.assertEqual(first, second)
        self.assertTrue(comparison["same_dataset"])
        self.assertTrue(comparison["same_initial_balance_and_execution_costs"])
        self.assertFalse(comparison["live_orders_submitted"])
        self.assertEqual(comparison["comparison_dimension"], "matured_L11_learning_feedback_only")
        self.assertEqual(comparison["delta_learning_minus_baseline"]["final_equity"], 150.0)
        self.assertEqual(comparison["delta_learning_minus_baseline"]["total_trades"], 1)
        self.assertIn("diagnostic_only", comparison["forecast_ev_and_bayesian_confidence"])


    def test_risk_adjusted_metrics_are_withheld_without_verified_session_cadence(self):
        from types import SimpleNamespace

        curve = [
            SimpleNamespace(equity=1000.0),
            SimpleNamespace(equity=None),
            SimpleNamespace(equity=1010.0),
        ]

        metrics = _risk_adjusted_metrics_diagnostic(curve)

        self.assertEqual(metrics["status"], "unavailable")
        self.assertIsNone(metrics["sharpe_ratio"])
        self.assertIsNone(metrics["sortino_ratio"])
        self.assertIsNone(metrics["annualized_return_pct"])
        self.assertEqual(metrics["observation_count"], 3)
        self.assertEqual(metrics["complete_equity_observations"], 2)
        self.assertEqual(metrics["incomplete_equity_observations"], 1)
        self.assertIsNone(metrics["periods_per_year"])
        self.assertFalse(metrics["verified_exchange_session_calendar"])
        self.assertIn("equal trading-period spacing cannot be established", metrics["reason"])


    def test_rejects_manifest_counts_or_symbol_ranges_that_do_not_match_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp))
            manifest_path = path.with_suffix(".csv.manifest.json")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["row_count"] = 99
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "manifest mismatch for row_count"):
                load_dataset(path)

    def test_rejects_empty_historical_csv_even_with_valid_sidecars(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._write_dataset(Path(temp))
            path.write_text(
                "timestamp,symbol,open,high,low,close,volume\n",
                encoding="utf-8",
            )
            manifest_path = path.with_suffix(".csv.manifest.json")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest.update({
                "row_count": 0,
                "unique_symbol_timestamp_count": 0,
                "duplicate_symbol_timestamp_count": 0,
                "symbol_count": 0,
                "symbols": {},
            })
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "contains no candle rows"):
                load_dataset(path)


    def test_candle_coverage_reports_calendar_gaps_without_claiming_missing_sessions(self):
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from bot.historical_portfolio_backtest import _dataset_candle_coverage_diagnostics

        start = datetime(2025, 1, 6, 10, tzinfo=timezone.utc)
        candles = {
            "AAA": [
                SimpleNamespace(time=start),
                SimpleNamespace(time=start + timedelta(days=1)),
                SimpleNamespace(time=start + timedelta(days=5)),
            ],
            "BBB": [
                SimpleNamespace(time=start),
                SimpleNamespace(time=start + timedelta(days=1)),
            ],
        }

        report = _dataset_candle_coverage_diagnostics(candles)

        self.assertEqual(report["by_ticker"]["AAA"]["observed_candle_count"], 3)
        self.assertEqual(report["by_ticker"]["AAA"]["observed_calendar_date_gap_count"], 1)
        self.assertEqual(
            report["by_ticker"]["AAA"]["largest_calendar_days_between_observations"],
            4,
        )
        self.assertEqual(report["by_ticker"]["BBB"]["observed_calendar_date_gap_count"], 0)
        self.assertIn("cannot be distinguished", report["interpretation"])


if __name__ == "__main__":
    unittest.main()
