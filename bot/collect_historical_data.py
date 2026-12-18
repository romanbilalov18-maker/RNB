"""Export completed daily T-Invest candles for the RNB historical paper replay.

This module reads only the current shares catalog and market-data candles. It
never accesses accounts, orders, or trading endpoints. The output is a CSV plus
coverage/manifest sidecars required by historical_portfolio_backtest.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, time, timedelta, timezone
import json
import math
from pathlib import Path
import time as time_module


DATA_SOURCE = "T-Invest API"
MAX_DAILY_HISTORY_DAYS = 6 * 366
DEFAULT_HISTORY_YEARS = 5
DEFAULT_MAX_INSTRUMENTS = 50
CSV_FIELDS = ("timestamp", "symbol", "open", "high", "low", "close", "volume")


def _number(value: object) -> float:
    units = getattr(value, "units", None)
    nano = getattr(value, "nano", None)
    if units is not None:
        result = float(units) + float(nano or 0) / 1_000_000_000
    else:
        result = float(value)
    if not math.isfinite(result):
        raise ValueError("market-data value must be finite")
    return result


def _validate_range(start: datetime, end: datetime) -> None:
    for label, value in (("start", start), ("end", end)):
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{label} must be a timezone-aware datetime")
    if start >= end:
        raise ValueError("start must be earlier than end")
    if end - start <= timedelta(days=1):
        raise ValueError("daily candle request range must exceed one day")
    try:
        latest_allowed_date = start.date().replace(year=start.year + 6)
    except ValueError:
        # A February 29 start has no same calendar date six years later.
        latest_allowed_date = start.date().replace(year=start.year + 6, day=28)
    if end.date() > latest_allowed_date:
        raise ValueError("T-Invest daily candle request range must not exceed six calendar years")


def _verified_candle_rows(ticker: str, raw_candles) -> tuple[list[dict], int, int]:
    """Keep only complete, unique, timestamped and internally valid OHLCV bars."""
    by_timestamp = {}
    rejected = 0
    duplicates = 0
    for candle in raw_candles or ():
        if getattr(candle, "is_complete", None) is not True:
            rejected += 1
            continue
        stamp = getattr(candle, "time", None)
        if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() is None:
            rejected += 1
            continue
        stamp = stamp.astimezone(timezone.utc)
        if stamp in by_timestamp:
            duplicates += 1
            continue
        try:
            values = {
                name: _number(getattr(candle, name))
                for name in ("open", "high", "low", "close", "volume")
            }
        except (AttributeError, TypeError, ValueError, OverflowError):
            rejected += 1
            continue
        if (
            min(values[name] for name in ("open", "high", "low", "close")) <= 0
            or values["volume"] < 0
            or values["high"] < max(values["open"], values["low"], values["close"])
            or values["low"] > min(values["open"], values["high"], values["close"])
        ):
            rejected += 1
            continue
        volume = values["volume"]
        by_timestamp[stamp] = {
            "timestamp": stamp.isoformat(),
            "symbol": ticker,
            "open": values["open"],
            "high": values["high"],
            "low": values["low"],
            "close": values["close"],
            "volume": int(volume) if volume.is_integer() else volume,
        }
    rows = [by_timestamp[key] for key in sorted(by_timestamp)]
    return rows, rejected, duplicates


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def collect_historical_dataset(
    client,
    *,
    start: datetime,
    end: datetime,
    output_path: Path,
    tickers: set[str] | None = None,
    max_instruments: int = DEFAULT_MAX_INSTRUMENTS,
    retry_attempts: int = 3,
    retry_delay_seconds: float = 1.0,
    sleep=time_module.sleep,
    interval=None,
) -> dict:
    """Fetch a deterministic current-universe sample and write validated sidecars.

    Any instrument request that exhausts retries aborts the export. A partial
    dataset is never silently presented as a complete requested sample.
    """
    _validate_range(start, end)
    if isinstance(max_instruments, bool) or not isinstance(max_instruments, int) or max_instruments <= 0:
        raise ValueError("max_instruments must be a positive integer")
    if isinstance(retry_attempts, bool) or not isinstance(retry_attempts, int) or retry_attempts <= 0:
        raise ValueError("retry_attempts must be a positive integer")
    if (
        isinstance(retry_delay_seconds, bool)
        or not isinstance(retry_delay_seconds, (int, float))
        or not math.isfinite(retry_delay_seconds)
        or retry_delay_seconds < 0
    ):
        raise ValueError("retry_delay_seconds must be finite and non-negative")

    if interval is None:
        from t_tech.invest import CandleInterval
        interval = CandleInterval.CANDLE_INTERVAL_DAY

    requested = None
    if tickers is not None:
        requested = {
            str(item).strip().upper()
            for item in tickers
            if isinstance(item, str) and str(item).strip()
        }
        if not requested:
            raise ValueError("ticker filter must contain at least one non-empty symbol")
        if len(requested) > max_instruments:
            raise ValueError("explicit ticker count exceeds max_instruments")

    catalog_response = client.instruments.shares()
    eligible = []
    for share in getattr(catalog_response, "instruments", ()) or ():
        ticker = str(getattr(share, "ticker", "") or "").strip().upper()
        currency = str(getattr(share, "currency", "") or "").upper()
        tradable = getattr(share, "api_trade_available_flag", True)
        if ticker and currency in {"RUB", "RUR"} and tradable is True:
            eligible.append(share)
    eligible_by_ticker = {str(share.ticker).strip().upper(): share for share in eligible}

    if requested is not None:
        missing = sorted(requested - set(eligible_by_ticker))
        if missing:
            raise ValueError(
                "requested tickers are absent from the current tradable RUB shares catalog: "
                + ", ".join(missing)
            )
        selected = [eligible_by_ticker[ticker] for ticker in sorted(requested)]
        selection_method = "explicit ticker allowlist from current T-Invest tradable RUB shares catalog"
    else:
        selected = sorted(eligible, key=lambda item: str(item.ticker).strip().upper())[:max_instruments]
        selection_method = (
            "first N tickers in alphabetical order from the current T-Invest tradable RUB "
            "shares catalog; this is not a point-in-time historical universe"
        )
    if not selected:
        raise ValueError("current T-Invest catalog returned no eligible RUB shares")

    rows = []
    instrument_records = []
    rejected_by_ticker = {}
    broker_duplicates_by_ticker = {}
    request_failures = []
    requested_symbols = []

    for share in selected:
        ticker = str(getattr(share, "ticker", "") or "").strip().upper()
        instrument_id = str(getattr(share, "uid", "") or getattr(share, "figi", "") or "").strip()
        if not instrument_id:
            request_failures.append({"ticker": ticker, "error": "instrument UID/FIGI missing"})
            continue
        requested_symbols.append(ticker)
        response = None
        last_error = None
        for attempt in range(1, retry_attempts + 1):
            try:
                response = client.market_data.get_candles(
                    instrument_id=instrument_id,
                    from_=start,
                    to=end,
                    interval=interval,
                )
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                if attempt < retry_attempts:
                    sleep(retry_delay_seconds * attempt)
        if last_error is not None:
            request_failures.append({
                "ticker": ticker,
                "instrument_id": instrument_id,
                "error": f"{type(last_error).__name__}: {last_error}",
            })
            continue

        ticker_rows, rejected, duplicates = _verified_candle_rows(
            ticker, getattr(response, "candles", ()) or ()
        )
        rows.extend(ticker_rows)
        rejected_by_ticker[ticker] = rejected
        broker_duplicates_by_ticker[ticker] = duplicates
        instrument_records.append({
            "ticker": ticker,
            "uid": str(getattr(share, "uid", "") or ""),
            "figi": str(getattr(share, "figi", "") or ""),
            "name": str(getattr(share, "name", "") or ""),
            "currency": str(getattr(share, "currency", "") or ""),
            "exchange": str(getattr(share, "exchange", "") or ""),
            "lot": getattr(share, "lot", None),
            "sector": str(getattr(share, "sector", "") or ""),
            "first_1day_candle_date": (
                getattr(share, "first_1day_candle_date", None).isoformat()
                if isinstance(getattr(share, "first_1day_candle_date", None), datetime)
                else None
            ),
            "catalog_snapshot_status": "present_in_current_TInvest_shares_catalog",
            "verified_completed_candles": len(ticker_rows),
            "rejected_incomplete_or_invalid_candles": rejected,
            "duplicate_broker_candles": duplicates,
        })

    if request_failures:
        raise RuntimeError(
            "Historical export aborted; one or more instrument requests failed after retries: "
            + json.dumps(request_failures, ensure_ascii=False)
        )
    if requested is not None:
        returned_tickers = {row["symbol"] for row in rows}
        missing_history = sorted(requested - returned_tickers)
        if missing_history:
            raise ValueError(
                "explicit ticker allowlist has no verified completed daily candles for: "
                + ", ".join(missing_history)
            )
    if not rows:
        raise ValueError("T-Invest returned no verified completed daily candles for the selected universe")

    rows.sort(key=lambda item: (item["timestamp"], item["symbol"]))
    per_symbol = {}
    for ticker in sorted({row["symbol"] for row in rows}):
        ticker_rows = [row for row in rows if row["symbol"] == ticker]
        timestamps = [row["timestamp"] for row in ticker_rows]
        per_symbol[ticker] = {
            "rows": len(ticker_rows),
            "start": min(timestamps),
            "end": max(timestamps),
        }

    output_path = Path(output_path)
    coverage_path = output_path.with_suffix(output_path.suffix + ".coverage.json")
    manifest_path = output_path.with_suffix(output_path.suffix + ".manifest.json")
    from io import StringIO
    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)

    coverage = {
        "data_source": DATA_SOURCE,
        "catalog_snapshot_at": datetime.now(timezone.utc).isoformat(),
        "instrument_records": instrument_records,
    }
    manifest = {
        "data_source": DATA_SOURCE,
        "collector": "bot.collect_historical_data",
        "collector_version": 1,
        "candle_interval": "CANDLE_INTERVAL_DAY",
        "candle_completion_status": "verified_completed_only",
        "data_integrity_status": "unique_symbol_timestamps",
        "row_count": len(rows),
        "unique_symbol_timestamp_count": len(rows),
        "duplicate_symbol_timestamp_count": 0,
        "broker_duplicate_candle_count": sum(broker_duplicates_by_ticker.values()),
        "rejected_incomplete_or_invalid_candle_count": sum(rejected_by_ticker.values()),
        "rejected_candles_by_ticker": rejected_by_ticker,
        "broker_duplicates_by_ticker": broker_duplicates_by_ticker,
        "symbol_count": len(per_symbol),
        "symbols": per_symbol,
        "sample_start": min(row["timestamp"] for row in rows),
        "sample_end": max(row["timestamp"] for row in rows),
        "requested_start": start.astimezone(timezone.utc).isoformat(),
        "requested_end": end.astimezone(timezone.utc).isoformat(),
        "requested_instruments": len(selected),
        "requested_symbols": requested_symbols,
        "returned_symbols": sorted(per_symbol),
        "max_instruments": max_instruments,
        "selection_method": selection_method,
        "historical_universe_reconstructed": False,
        "live_orders_submitted": False,
    }
    # Publish sidecars first and CSV last. The replay loader validates all three
    # and refuses a missing or inconsistent manifest after an interrupted write.
    _atomic_write(coverage_path, json.dumps(coverage, indent=2, ensure_ascii=False) + "\n")
    _atomic_write(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    _atomic_write(output_path, buffer.getvalue())
    return manifest


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("date must use YYYY-MM-DD format") from exc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=_parse_date, default=None, help="inclusive start date (YYYY-MM-DD)")
    parser.add_argument("--end", type=_parse_date, default=None, help="inclusive end date (YYYY-MM-DD); defaults to today UTC")
    parser.add_argument("--years", type=int, default=DEFAULT_HISTORY_YEARS, help="history years when --start is omitted (1..6)")
    parser.add_argument("--max-instruments", type=int, default=DEFAULT_MAX_INSTRUMENTS)
    parser.add_argument("--tickers", default="", help="optional comma-separated exact ticker allowlist")
    parser.add_argument("--output", type=Path, default=Path("data/level_01_history.csv"))
    args = parser.parse_args()
    if not 1 <= args.years <= 6:
        raise SystemExit("--years must be between 1 and 6")
    end_date = args.end or datetime.now(timezone.utc).date()
    start_date = args.start or (end_date - timedelta(days=365 * args.years))
    start = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end = datetime.combine(end_date, time.max, tzinfo=timezone.utc)
    _validate_range(start, end)

    import os
    token = os.getenv("INVEST_TOKEN", "").strip()
    if not token:
        raise SystemExit("INVEST_TOKEN is not configured; no API request was made")
    from t_tech.invest import Client

    tickers = (
        {item.strip().upper() for item in args.tickers.split(",") if item.strip()}
        if args.tickers.strip() else None
    )
    print("HISTORICAL_DATA_EXPORT=STARTED")
    print("DATA_SOURCE=T-Invest API; CANDLE_INTERVAL_DAY; COMPLETED_CANDLES_ONLY")
    print("EXECUTION_MODE=VIRTUAL_ONLY; LIVE_ORDERS_SUBMITTED=False")
    with Client(token) as client:
        manifest = collect_historical_dataset(
            client,
            start=start,
            end=end,
            output_path=args.output,
            tickers=tickers,
            max_instruments=args.max_instruments,
        )
    print(f"SYMBOLS={manifest['symbol_count']} CANDLE_ROWS={manifest['row_count']}")
    print(f"DATE_RANGE={manifest['sample_start']}..{manifest['sample_end']}")
    print(f"CSV={args.output}")
    print(f"COVERAGE={args.output}.coverage.json")
    print(f"MANIFEST={args.output}.manifest.json")


if __name__ == "__main__":
    main()
