import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from bot.collect_historical_data import (
    _validate_range,
    collect_historical_dataset,
)
from bot.historical_portfolio_backtest import load_dataset


class Quotation:
    def __init__(self, value):
        self.units = int(value)
        self.nano = int(round((value - int(value)) * 1_000_000_000))


def candle(stamp, *, complete=True, open_price=100, high=105, low=99, close=103, volume=1000):
    return SimpleNamespace(
        time=stamp,
        is_complete=complete,
        open=Quotation(open_price),
        high=Quotation(high),
        low=Quotation(low),
        close=Quotation(close),
        volume=volume,
    )


class FakeClient:
    def __init__(self, shares, candles_by_id):
        self.instruments = SimpleNamespace(
            shares=lambda: SimpleNamespace(instruments=shares)
        )
        self.market_data = SimpleNamespace()
        self.market_data.calls = []
        def get_candles(**kwargs):
            self.market_data.calls.append(kwargs)
            return SimpleNamespace(candles=candles_by_id[kwargs["instrument_id"]])
        self.market_data.get_candles = get_candles


class HistoricalDataCollectorTests(unittest.TestCase):
    def _share(self, ticker, uid, *, currency="RUB", tradable=True):
        return SimpleNamespace(
            ticker=ticker, uid=uid, figi=f"figi-{uid}", name=f"{ticker} name",
            currency=currency, api_trade_available_flag=tradable,
            exchange="MOEX", lot=10, sector="Financial",
            first_1day_candle_date=None,
        )

    def test_exports_only_verified_unique_valid_daily_candles_and_loader_accepts_output(self):
        stamp = datetime(2025, 1, 2, tzinfo=timezone.utc)
        shares = [
            self._share("AAA", "uid-aaa"),
            self._share("BBB", "uid-bbb", currency="USD"),
            self._share("CCC", "uid-ccc", tradable=False),
        ]
        client = FakeClient(shares, {
            "uid-aaa": [
                candle(stamp),
                candle(stamp),  # duplicate timestamp: first broker observation wins
                candle(stamp + timedelta(days=1), complete=False),
                candle(stamp + timedelta(days=2), high=90),  # inconsistent OHLC
                candle(stamp + timedelta(days=3), close=104),
            ],
        })
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "history.csv"
            manifest = collect_historical_dataset(
                client,
                start=stamp - timedelta(days=2),
                end=stamp + timedelta(days=10),
                output_path=path,
                max_instruments=10,
                retry_attempts=1,
                sleep=lambda _: None,
                interval="DAY_FOR_TEST",
            )
            candles, metadata, loaded_manifest = load_dataset(path)

        self.assertEqual(manifest["symbol_count"], 1)
        self.assertEqual(manifest["row_count"], 2)
        self.assertEqual(manifest["broker_duplicate_candle_count"], 1)
        self.assertEqual(manifest["rejected_incomplete_or_invalid_candle_count"], 2)
        self.assertEqual(len(client.market_data.calls), 1)
        self.assertEqual(client.market_data.calls[0]["interval"], "DAY_FOR_TEST")
        self.assertEqual(set(candles), {"AAA"})
        self.assertEqual(len(candles["AAA"]), 2)
        self.assertIn("AAA", metadata)
        self.assertEqual(loaded_manifest["data_source"], "T-Invest API")

    def test_explicit_ticker_filter_fails_closed_for_unknown_or_non_rub_tickers(self):
        client = FakeClient(
            [self._share("AAA", "uid-aaa"), self._share("BBB", "uid-bbb", currency="USD")],
            {"uid-aaa": []},
        )
        with self.assertRaisesRegex(ValueError, "absent from the current tradable RUB shares catalog: BBB"):
            collect_historical_dataset(
                client,
                start=datetime(2025, 1, 1, tzinfo=timezone.utc),
                end=datetime(2025, 1, 5, tzinfo=timezone.utc),
                output_path=Path("unused.csv"),
                tickers={"BBB"},
                retry_attempts=1,
                interval="DAY",
            )
        self.assertEqual(client.market_data.calls, [])

    def test_explicit_ticker_allowlist_fails_when_any_symbol_has_no_completed_history(self):
        stamp = datetime(2025, 1, 2, tzinfo=timezone.utc)
        shares = [self._share("AAA", "uid-aaa"), self._share("BBB", "uid-bbb")]
        client = FakeClient(shares, {
            "uid-aaa": [candle(stamp)],
            "uid-bbb": [candle(stamp, complete=False)],
        })
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "history.csv"
            with self.assertRaisesRegex(ValueError, "no verified completed daily candles for: BBB"):
                collect_historical_dataset(
                    client,
                    start=stamp - timedelta(days=2),
                    end=stamp + timedelta(days=5),
                    output_path=path,
                    tickers={"AAA", "BBB"},
                    retry_attempts=1,
                    sleep=lambda _: None,
                    interval="DAY",
                )
            self.assertFalse(path.exists())

    def test_request_failure_aborts_without_publishing_partial_dataset(self):
        share = self._share("AAA", "uid-aaa")
        client = FakeClient([share], {})
        def fail(**kwargs):
            client.market_data.calls.append(kwargs)
            raise RuntimeError("API unavailable")
        client.market_data.get_candles = fail
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "history.csv"
            with self.assertRaisesRegex(RuntimeError, "export aborted"):
                collect_historical_dataset(
                    client,
                    start=datetime(2025, 1, 1, tzinfo=timezone.utc),
                    end=datetime(2025, 1, 5, tzinfo=timezone.utc),
                    output_path=path,
                    retry_attempts=2,
                    retry_delay_seconds=0,
                    sleep=lambda _: None,
                    interval="DAY",
                )
            self.assertFalse(path.exists())
            self.assertFalse(path.with_suffix(".csv.coverage.json").exists())
            self.assertEqual(len(client.market_data.calls), 2)

    def test_date_range_must_be_timezone_aware_and_within_six_year_api_limit(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            _validate_range(datetime(2025, 1, 1), datetime(2025, 1, 5, tzinfo=timezone.utc))
        with self.assertRaisesRegex(ValueError, "must not exceed six calendar years"):
            _validate_range(
                datetime(2019, 1, 1, tzinfo=timezone.utc),
                datetime(2026, 1, 2, tzinfo=timezone.utc),
            )

    def test_six_calendar_year_daily_history_range_is_accepted_inclusive(self):
        _validate_range(
            datetime(2020, 12, 18, tzinfo=timezone.utc),
            datetime(2026, 12, 18, 23, 59, tzinfo=timezone.utc),
        )

    def test_explicit_ticker_count_cannot_exceed_configured_limit(self):
        client = FakeClient([self._share("AAA", "uid-aaa")], {"uid-aaa": []})
        with self.assertRaisesRegex(ValueError, "exceeds max_instruments"):
            collect_historical_dataset(
                client,
                start=datetime(2025, 1, 1, tzinfo=timezone.utc),
                end=datetime(2025, 1, 5, tzinfo=timezone.utc),
                output_path=Path("unused.csv"),
                tickers={"AAA", "BBB"},
                max_instruments=1,
                interval="DAY",
            )


if __name__ == "__main__":
    unittest.main()
