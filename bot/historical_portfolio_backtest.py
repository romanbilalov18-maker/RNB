"""Run a real-data historical portfolio replay using RNB's paper execution stack.

Input candles must be exported from T-Invest. No synthetic prices or live orders
are used. The current instrument catalog is metadata only and is explicitly
reported as a source of survivorship/point-in-time limitations.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from bot.historical_replay import HistoricalReplay, iter_historical_cycles
from bot.paper_executor import PaperExecutor
from bot.virtual_portfolio import VirtualPortfolio


def _risk_adjusted_metrics_diagnostic(equity_curve) -> dict:
    """Explain why annualized risk metrics are withheld for this replay.

    Replay points are emitted on the union of observed ticker-candle timestamps.
    Without a verified exchange-session calendar, equal trading-period spacing
    cannot be established. Incomplete mark-to-market points also invalidate a
    return series. Never annualize Sharpe/Sortino from an assumed 252 periods.
    """
    points = tuple(equity_curve or ())
    complete = sum(point.equity is not None for point in points)
    incomplete = len(points) - complete
    return {
        "status": "unavailable",
        "sharpe_ratio": None,
        "sortino_ratio": None,
        "annualized_return_pct": None,
        "annualized_volatility_pct": None,
        "observation_count": len(points),
        "complete_equity_observations": complete,
        "incomplete_equity_observations": incomplete,
        "periods_per_year": None,
        "verified_exchange_session_calendar": False,
        "sampling_basis": "union_of_observed_ticker_candle_timestamps",
        "reason": (
            "A verified exchange-session calendar is unavailable, so equal "
            "trading-period spacing cannot be established; annualized Sharpe "
            "and Sortino are withheld rather than calculated from irregular "
            "or incomplete observations."
        ),
    }


def _equal_weight_buy_and_hold_baseline(
    candles_by_ticker: dict[str, list[object]],
    initial_balance: float,
) -> dict:
    """Calculate a no-trade, equal-weight benchmark without execution costs."""
    if (
        isinstance(initial_balance, bool)
        or not isinstance(initial_balance, (int, float))
        or not math.isfinite(initial_balance)
        or initial_balance <= 0
    ):
        raise ValueError("initial_balance must be a positive finite number")

    clean = {
        ticker: tuple(sorted(bars, key=lambda bar: bar.time))
        for ticker, bars in candles_by_ticker.items()
        if bars
    }
    if not clean:
        return {
            "available": False,
            "method": "equal_weight_buy_and_hold",
            "initial_balance": initial_balance,
            "final_equity": None,
            "total_return_pct": None,
            "max_drawdown_pct": None,
            "symbols": 0,
        }

    allocation = initial_balance / len(clean)
    units = {}
    for ticker, bars in clean.items():
        first_close = float(getattr(bars[0], "close"))
        if not math.isfinite(first_close) or first_close <= 0:
            return {
                "available": False,
                "method": "equal_weight_buy_and_hold",
                "initial_balance": initial_balance,
                "final_equity": None,
                "total_return_pct": None,
                "max_drawdown_pct": None,
                "symbols": len(clean),
                "reason": "first close unavailable or invalid",
            }
        units[ticker] = allocation / first_close

    timestamps = sorted({
        candle.time
        for bars in clean.values()
        for candle in bars
    })
    latest = {}
    equity_curve = []
    for stamp in timestamps:
        for ticker, bars in clean.items():
            while bars and bars[0].time <= stamp:
                latest[ticker] = float(bars[0].close)
                bars = bars[1:]
            clean[ticker] = bars
        if len(latest) == len(units):
            equity = sum(
                units[ticker] * latest[ticker]
                for ticker in units
            )
            if math.isfinite(equity):
                equity_curve.append(equity)

    if not equity_curve:
        final_equity = None
        max_drawdown_pct = None
    else:
        final_equity = equity_curve[-1]
        peak = equity_curve[0]
        max_drawdown_pct = 0.0
        for equity in equity_curve:
            peak = max(peak, equity)
            if peak > 0:
                max_drawdown_pct = max(
                    max_drawdown_pct,
                    (peak - equity) / peak * 100.0,
                )

    total_return_pct = (
        (final_equity - initial_balance) / initial_balance * 100.0
        if final_equity is not None else None
    )
    return {
        "available": final_equity is not None,
        "method": "equal_weight_buy_and_hold",
        "initial_balance": initial_balance,
        "final_equity": final_equity,
        "total_return_pct": total_return_pct,
        "max_drawdown_pct": max_drawdown_pct,
        "symbols": len(clean),
        "cost_assumption": "no commissions, spread or slippage",
    }


def load_dataset(
    csv_path: Path,
    *,
    tickers: set[str] | None = None,
) -> tuple[dict[str, list[object]], dict, dict]:
    coverage_path = csv_path.with_suffix(csv_path.suffix + ".coverage.json")
    manifest_path = csv_path.with_suffix(csv_path.suffix + ".manifest.json")
    if not csv_path.is_file() or not coverage_path.is_file() or not manifest_path.is_file():
        raise FileNotFoundError(
            "Expected T-Invest CSV plus .coverage.json and .manifest.json sidecars"
        )
    coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if coverage.get("data_source") != "T-Invest API" or manifest.get("data_source") != "T-Invest API":
        raise ValueError("Historical replay accepts only datasets marked as T-Invest API")
    if manifest.get("data_integrity_status") != "unique_symbol_timestamps":
        raise ValueError("Dataset contains duplicate symbol/timestamp rows")
    if manifest.get("candle_completion_status") != "verified_completed_only":
        raise ValueError("Historical replay requires T-Invest verified completed daily candles")

    metadata = {
        str(item.get("ticker") or "").strip().upper(): item
        for item in coverage.get("instrument_records", [])
        if item.get("ticker")
        and item.get("catalog_snapshot_status") == "present_in_current_TInvest_shares_catalog"
    }
    candles: dict[str, list[object]] = {}
    seen = set()
    source_timestamps: dict[str, list[str]] = {}
    source_row_count = 0
    with csv_path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"timestamp", "symbol", "open", "high", "low", "close", "volume"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError("Historical CSV is missing required OHLCV columns")
        for line_number, row in enumerate(reader, start=2):
            ticker = str(row["symbol"] or "").strip().upper()
            if not ticker:
                raise ValueError(f"CSV line {line_number}: empty ticker")
            timestamp_text = str(row["timestamp"] or "").strip()
            if not timestamp_text:
                raise ValueError(f"CSV line {line_number}: empty timestamp")
            try:
                stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
                values = {key: float(row[key]) for key in ("open", "high", "low", "close", "volume")}
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"CSV line {line_number}: invalid timestamp/OHLCV") from exc
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError(f"CSV line {line_number}: timestamp must include timezone")
            if not all(math.isfinite(value) for value in values.values()):
                raise ValueError(f"CSV line {line_number}: non-finite OHLCV")
            if min(values[key] for key in ("open", "high", "low", "close")) <= 0 or values["volume"] < 0:
                raise ValueError(f"CSV line {line_number}: invalid OHLCV bounds")
            if values["high"] < max(values["open"], values["low"], values["close"]):
                raise ValueError(f"CSV line {line_number}: high is inconsistent with OHLC")
            if values["low"] > min(values["open"], values["high"], values["close"]):
                raise ValueError(f"CSV line {line_number}: low is inconsistent with OHLC")
            key = (ticker, stamp)
            if key in seen:
                raise ValueError(f"CSV line {line_number}: duplicate ticker/timestamp")
            seen.add(key)
            source_row_count += 1
            source_timestamps.setdefault(ticker, []).append(timestamp_text)
            # The exporter only writes candles returned by the broker completion
            # verifier; preserve that provenance for ATR and position-health checks.
            candles.setdefault(ticker, []).append(
                SimpleNamespace(time=stamp, is_complete=True, **values)
            )

    if source_row_count == 0:
        raise ValueError("T-Invest historical dataset contains no candle rows")

    # The manifest is part of the evidence trail shown in the final report.
    # Verify its counts and per-symbol ranges against the actual CSV instead
    # of trusting stale or manually edited sidecar metadata.
    expected_symbols = {
        ticker: {
            "rows": len(timestamps),
            "start": min(timestamps),
            "end": max(timestamps),
        }
        for ticker, timestamps in sorted(source_timestamps.items())
    }
    manifest_checks = {
        "row_count": source_row_count,
        "unique_symbol_timestamp_count": len(seen),
        "duplicate_symbol_timestamp_count": 0,
        "symbol_count": len(source_timestamps),
        "symbols": expected_symbols,
        "sample_start": min(
            timestamp for values in source_timestamps.values() for timestamp in values
        ),
        "sample_end": max(
            timestamp for values in source_timestamps.values() for timestamp in values
        ),
    }
    for field, actual in manifest_checks.items():
        if manifest.get(field) != actual:
            raise ValueError(
                f"Dataset manifest mismatch for {field}: "
                f"expected {actual!r}, found {manifest.get(field)!r}"
            )

    if tickers is not None:
        requested = {
            str(ticker).strip().upper()
            for ticker in tickers
            if isinstance(ticker, str) and str(ticker).strip()
        }
        if not requested:
            raise ValueError("ticker filter must contain at least one non-empty symbol")
        missing = sorted(requested - set(candles))
        if missing:
            raise ValueError(
                "requested ticker filter contains symbols absent from T-Invest dataset: "
                + ", ".join(missing)
            )
        candles = {ticker: bars for ticker, bars in candles.items() if ticker in requested}

    for ticker, bars in candles.items():
        bars.sort(key=lambda item: item.time)
        item = metadata.get(ticker)
        if item is None:
            raise ValueError(f"{ticker}: no matching current T-Invest catalog metadata")
        if not item.get("uid") and not item.get("figi"):
            raise ValueError(f"{ticker}: instrument UID/FIGI unavailable")
        lot = item.get("lot")
        # Current catalog metadata is not historical point-in-time lot data.
        if isinstance(lot, bool) or not isinstance(lot, int) or lot <= 0:
            raise ValueError(f"{ticker}: valid current T-Invest lot size unavailable")
    return candles, metadata, manifest




def _dataset_candle_coverage_diagnostics(candles_by_ticker):
    """Describe observed date gaps without assuming an exchange calendar."""
    from zoneinfo import ZoneInfo

    coverage = {}
    for ticker, candles in sorted(candles_by_ticker.items()):
        dates = sorted({
            candle.time.astimezone(ZoneInfo("Europe/Moscow")).date()
            for candle in candles
            if isinstance(getattr(candle, "time", None), datetime)
            and candle.time.tzinfo is not None
            and candle.time.utcoffset() is not None
        })
        gaps = []
        for previous, current in zip(dates, dates[1:]):
            calendar_days = (current - previous).days
            if calendar_days > 1:
                gaps.append({
                    "after": previous.isoformat(),
                    "before": current.isoformat(),
                    "calendar_days_between_observations": calendar_days,
                    "intervening_calendar_days": calendar_days - 1,
                })
        coverage[ticker] = {
            "observed_candle_count": len(candles),
            "first_observed_session_date": dates[0].isoformat() if dates else None,
            "last_observed_session_date": dates[-1].isoformat() if dates else None,
            "observed_calendar_date_gap_count": len(gaps),
            "largest_calendar_days_between_observations": max(
                (item["calendar_days_between_observations"] for item in gaps),
                default=None,
            ),
            "observed_calendar_date_gaps": gaps,
        }
    return {
        "by_ticker": coverage,
        "interpretation": (
            "Calendar-date gaps are descriptive only. Weekends, exchange holidays, "
            "suspensions, and missing broker candles cannot be distinguished without "
            "a verified historical exchange-session calendar."
        ),
    }

def _build_open_position_report(portfolio, market_prices, equity_curve):
    """Report every remaining holding without inventing marks for missing quotes."""
    performance = {
        item.ticker: item
        for item in portfolio.position_performance(market_prices)
    }
    details = []
    missing_final_quotes = []
    priced_market_value = 0.0
    priced_cost_basis = 0.0

    for ticker, position in sorted(portfolio.positions.items()):
        item = performance.get(ticker)
        cost_basis = position.quantity * position.average_price
        if item is None:
            missing_final_quotes.append(ticker)
            details.append({
                "ticker": ticker,
                "quantity": position.quantity,
                "average_entry_price": position.average_price,
                "cost_basis": cost_basis,
                "market_price": None,
                "market_value": None,
                "unrealized_pnl_before_exit_costs": None,
                "estimated_net_if_sold_now": None,
                "valuation_status": "MISSING_FINAL_QUOTE",
            })
            continue

        priced_market_value += item.current_value
        priced_cost_basis += item.invested_value
        details.append({
            "ticker": ticker,
            "quantity": item.quantity,
            "average_entry_price": item.average_price,
            "cost_basis": item.invested_value,
            "market_price": item.market_price,
            "market_value": item.current_value,
            "unrealized_pnl_before_exit_costs": item.unrealized_pnl,
            "estimated_sell_commission": item.estimated_sell_commission,
            "estimated_net_if_sold_now": item.net_if_sold_now,
            "valuation_status": "PRICED",
        })

    missing_cycles = {}
    incomplete_cycles = 0
    for point in equity_curve:
        if point.unpriced_tickers:
            incomplete_cycles += 1
            for ticker in point.unpriced_tickers:
                missing_cycles[ticker] = missing_cycles.get(ticker, 0) + 1

    summary = {
        "valuation_complete": not missing_final_quotes,
        "priced_positions": len(details) - len(missing_final_quotes),
        "unpriced_positions": len(missing_final_quotes),
        "missing_final_quote_tickers": missing_final_quotes,
        "priced_positions_market_value": priced_market_value,
        "priced_positions_cost_basis": priced_cost_basis,
        "incomplete_mark_to_market_cycles": incomplete_cycles,
        "unpriced_ticker_cycle_counts": dict(sorted(missing_cycles.items())),
    }
    return details, summary

def run_replay(
    csv_path: Path,
    *,
    initial_balance: float = 100_000.0,
    commission_rate: float = 0.0005,
    reserve_rate: float = 0.7,
    risk_budget_percent: float = 1.0,
    take_profit_percent: float = 0.15,
    estimated_slippage_bps: float = 1.0,
    fallback_spread_percent: float = 0.02,
    minimum_net_return_percent: float = 0.0,
    take_profit_r_multiple: float | None = None,
    reentry_cooldown_sessions: int = 0,
    tickers: set[str] | None = None,
    enable_learning_feedback: bool = True,
) -> dict:
    if not isinstance(enable_learning_feedback, bool):
        raise ValueError("enable_learning_feedback must be boolean")
    if not math.isfinite(minimum_net_return_percent) or not 0 <= minimum_net_return_percent <= 1:
        raise ValueError("minimum_net_return_percent must be finite and in [0, 1]")
    if take_profit_r_multiple is not None and (
        not math.isfinite(take_profit_r_multiple) or take_profit_r_multiple <= 0
    ):
        raise ValueError("take_profit_r_multiple must be finite and positive")
    if isinstance(reentry_cooldown_sessions, bool) or not isinstance(reentry_cooldown_sessions, int) or reentry_cooldown_sessions < 0:
        raise ValueError("reentry_cooldown_sessions must be a non-negative integer")
    candles, metadata, manifest = load_dataset(csv_path, tickers=tickers)
    instrument_ids = {
        ticker: str(item.get("uid") or item.get("figi"))
        for ticker, item in metadata.items() if ticker in candles
    }
    lots = {ticker: int(metadata[ticker]["lot"]) for ticker in candles}
    exchanges = {
        ticker: {"instrument_exchange": str(metadata[ticker].get("exchange") or "").strip()}
        for ticker in candles
    }
    if any(not value["instrument_exchange"] for value in exchanges.values()):
        missing = sorted(ticker for ticker, value in exchanges.items() if not value["instrument_exchange"])
        raise ValueError(f"Missing exchange metadata for: {', '.join(missing)}")

    portfolio = VirtualPortfolio(
        initial_balance=initial_balance,
        commission_rate=commission_rate,
        profit_reserve_rate=reserve_rate,
    )
    executor = PaperExecutor(
        take_profit=take_profit_percent / 100.0,
        risk_budget_pct=risk_budget_percent / 100.0,
        estimated_slippage_bps=estimated_slippage_bps,
        fallback_spread_pct=fallback_spread_percent / 100.0,
        minimum_net_return=minimum_net_return_percent / 100.0,
        take_profit_r_multiple=take_profit_r_multiple,
        reentry_cooldown_sessions=reentry_cooldown_sessions,
    )
    cycles = iter_historical_cycles(
        candles,
        instrument_ids=instrument_ids,
        lot_sizes=lots,
        sessions_by_ticker=exchanges,
        tradable_tickers=set(candles),
        min_history=20,
        momentum_period=10,
        portfolio=portfolio,
        enable_learning_feedback=enable_learning_feedback,
        sectors_by_ticker={
            ticker: str(item.get("sector")).strip()
            for ticker, item in metadata.items()
            if isinstance(item.get("sector"), str) and item.get("sector").strip()
        },
    )
    last_scan = None

    def tracked_cycles():
        nonlocal last_scan
        for cycle in cycles:
            last_scan = cycle.scan
            yield cycle

    result = HistoricalReplay(portfolio, executor).run(tracked_cycles())
    final_prices = getattr(last_scan, "valuation_prices", None)
    if final_prices is None:
        final_prices = getattr(last_scan, "current_prices", {}) or {}
    open_position_details, position_valuation = _build_open_position_report(
        portfolio, final_prices, result.equity_curve
    )
    accounting_reconciliation = portfolio.accounting_reconciliation(final_prices)
    report = {
        "report_type": "RNB_HISTORICAL_PORTFOLIO_REPLAY",
        "data_source": "T-Invest API",
        "execution_mode": "VIRTUAL_ONLY",
        "buy_and_hold_baseline": _equal_weight_buy_and_hold_baseline(
            candles,
            initial_balance,
        ),
        "execution_cost_assumptions": {
            "estimated_slippage_bps_each_side": estimated_slippage_bps,
            "historical_slippage_applied_to_virtual_entry_fills": True,
            "historical_slippage_applied_to_virtual_exit_fills": True,
            "fallback_spread_percent_full": fallback_spread_percent,
            "fallback_half_spread_applied_to_each_historical_fill": True,
            "fallback_spread_used_for_entry_eligibility_screen_and_realized_fills": True,
            "historical_order_book_spread_available": False,
        },
        "execution_fill_model": {
            "partial_fills_modeled": False,
            "daily_volume_used_for_open_fill_capacity": False,
            "historical_order_book_queue_position_modeled": False,
            "reason": (
                "Daily candle volume is a full-session total and does not identify "
                "liquidity available at the next session open; no intraday volume "
                "path or order-book queue is present in this dataset."
            ),
        },
        "live_orders_submitted": False,
        "historical_universe_reconstructed": False,
        "known_bias": "Current scanner universe and current catalog metadata; survivorship/selection bias and historical lot-size changes are not reconstructed.",
        "dataset": {
            "symbols": len(candles),
            "candle_rows": sum(len(items) for items in candles.values()),
            "start": manifest.get("sample_start"),
            "end": manifest.get("sample_end"),
            "selection_method": manifest.get("selection_method"),
            "universe_filter": sorted(candles) if tickers is not None else None,
            "candle_coverage_diagnostics": _dataset_candle_coverage_diagnostics(candles),
        },
        "settings": {
            "initial_balance": initial_balance,
            "commission_rate_per_side": commission_rate,
            "profit_reserve_rate": reserve_rate,
            "risk_budget_percent": risk_budget_percent,
            "take_profit_percent": take_profit_percent,
            "minimum_net_return_percent": minimum_net_return_percent,
            "take_profit_r_multiple": take_profit_r_multiple,
            "reentry_cooldown_sessions": reentry_cooldown_sessions,
            "execution_price": "next daily open; existing-position Stop Loss/Take Profit may fill at a daily OHLC trigger or gap open; adverse slippage and half fallback spread applied to each historical fill",
            "intraday_ohlc_ambiguity": "if stop and target are both touched in one daily candle, stop is assumed first (conservative)",
            "signal_data": "only prior completed daily candles; current-day OHLC is execution-only",
        },
        "portfolio": {
            "final_equity": result.final_equity,
            "total_return_pct": result.total_return_pct,
            "realized_pnl": result.realized_pnl,
            "commissions": result.commissions,
            "protected_cash": result.protected_cash,
            "spendable_cash": float(portfolio.cash),
            "open_positions": len(portfolio.positions),
            "open_position_details": open_position_details,
            "position_valuation": position_valuation,
            "accounting_reconciliation": accounting_reconciliation,
            "total_trades": result.total_trades,
            "buy_trades": result.buy_trades,
            "sell_trades": result.sell_trades,
            "max_drawdown": result.max_drawdown,
            "max_drawdown_pct": result.max_drawdown_pct,
            "risk_adjusted_metrics": _risk_adjusted_metrics_diagnostic(result.equity_curve),
            "warnings": list(result.warnings),
            "decision_diagnostics": result.decision_diagnostics,
            "learning_feedback_enabled": enable_learning_feedback,
            "shadow_expected_value": result.shadow_expected_value,
            "shadow_expected_value_history": {
                "snapshots": len(result.shadow_expected_value_history),
                "ready_snapshots": sum(bool(item.get("available")) for item in result.shadow_expected_value_history),
                "maximum_sample_count": max((int(item.get("sample_count", 0)) for item in result.shadow_expected_value_history), default=0),
                "latest_as_of": result.shadow_expected_value_history[-1].get("as_of") if result.shadow_expected_value_history else None,
            },
        },
        "trades": [
            {
                "timestamp": trade.timestamp.isoformat() if hasattr(trade.timestamp, "isoformat") else str(trade.timestamp),
                "ticker": trade.ticker,
                "side": trade.side,
                "quantity": trade.quantity,
                "price": trade.price,
                "commission": trade.commission,
                "realized_pnl": trade.realized_pnl,
                "reserve_transfer": trade.reserve_transfer,
                "reason": trade.reason,
            }
            for trade in portfolio.trades
        ],
        "equity_curve": [
            {
                "timestamp": point.timestamp.isoformat(),
                "equity": point.equity,
                "cash": point.cash,
                "protected_cash": point.protected_cash,
                "open_positions": point.open_positions,
                "unpriced_tickers": list(point.unpriced_tickers),
            }
            for point in result.equity_curve
        ],
        "limitations": [
            "The historical universe is not reconstructed point-in-time.",
            "Current lot sizes and exchange metadata are used; historical changes are unavailable in the exported dataset.",
            "Daily bars do not reveal intraday event order; when both stop and target are touched in one candle, the replay conservatively assumes the stop occurred first. Actual historical bid/ask quotes and queue position are unavailable; configured fallback spread and slippage assumptions are applied to virtual fills, but partial fills are not modeled.",
            "Daily candle volume is a full-session total and is not used to infer liquidity available at the next session open; order-size participation and partial execution remain unmodeled.",
            "The daily candle's existence is used as evidence of a trading day; this is not a full historical exchange schedule.",
            "Results are research diagnostics, not a profitability guarantee or authorization for real-money trading.",
        ],
    }
    return report




def run_learning_feedback_comparison(
    csv_path: Path, *, initial_balance: float = 100_000.0,
    commission_rate: float = 0.0005, reserve_rate: float = 0.7,
    risk_budget_percent: float = 1.0, take_profit_percent: float = 0.15,
    estimated_slippage_bps: float = 1.0, fallback_spread_percent: float = 0.02,
    minimum_net_return_percent: float = 0.0,
    take_profit_r_multiple: float | None = None,
    reentry_cooldown_sessions: int = 0,
    tickers: set[str] | None = None,
) -> dict:
    """Paired virtual replay: same strategy/settings, with vs without L11 feedback.

    This isolates the effect of matured learning observations. It does not
    claim to isolate Forecast EV or Bayesian confidence, both diagnostic-only.
    """
    shared = {
        "initial_balance": initial_balance,
        "commission_rate": commission_rate,
        "reserve_rate": reserve_rate,
        "risk_budget_percent": risk_budget_percent,
        "take_profit_percent": take_profit_percent,
        "estimated_slippage_bps": estimated_slippage_bps,
        "fallback_spread_percent": fallback_spread_percent,
        "minimum_net_return_percent": minimum_net_return_percent,
        "take_profit_r_multiple": take_profit_r_multiple,
        "reentry_cooldown_sessions": reentry_cooldown_sessions,
        "tickers": tickers,
    }
    baseline = run_replay(
        csv_path, **shared, enable_learning_feedback=False
    )
    learning = run_replay(
        csv_path, **shared, enable_learning_feedback=True
    )

    def metrics(report):
        p = report["portfolio"]
        return {
            "final_equity": p["final_equity"],
            "total_return_pct": p["total_return_pct"],
            "realized_pnl": p["realized_pnl"],
            "commissions": p["commissions"],
            "max_drawdown": p["max_drawdown"],
            "max_drawdown_pct": p["max_drawdown_pct"],
            "total_trades": p["total_trades"],
            "buy_trades": p["buy_trades"],
            "sell_trades": p["sell_trades"],
            "protected_reserve": p["protected_cash"],
            "spendable_cash": p["spendable_cash"],
            "open_positions": p["open_positions"],
            "warnings": p["warnings"],
        }

    baseline_metrics = metrics(baseline)
    learning_metrics = metrics(learning)
    comparable = baseline["dataset"] == learning["dataset"]
    deltas = {}
    for key in (
        "final_equity", "total_return_pct", "realized_pnl", "commissions",
        "max_drawdown", "max_drawdown_pct", "total_trades", "buy_trades",
        "sell_trades", "protected_reserve", "spendable_cash", "open_positions",
    ):
        left, right = baseline_metrics[key], learning_metrics[key]
        deltas[key] = (
            right - left
            if isinstance(left, (int, float)) and not isinstance(left, bool)
            and isinstance(right, (int, float)) and not isinstance(right, bool)
            else None
        )
    return {
        "report_type": "RNB_LEARNING_FEEDBACK_PAIRED_COMPARISON",
        "data_source": "T-Invest API",
        "execution_mode": "VIRTUAL_ONLY",
        "live_orders_submitted": False,
        "comparison_dimension": "matured_L11_learning_feedback_only",
        "forecast_ev_and_bayesian_confidence": "diagnostic_only_not_applied_to_decisions",
        "same_dataset": comparable,
        "dataset": baseline["dataset"],
        "same_initial_balance_and_execution_costs": True,
        "settings": {
            "initial_balance": initial_balance,
            "commission_rate_per_side": commission_rate,
            "estimated_slippage_bps_each_side": estimated_slippage_bps,
            "fallback_spread_percent_full": fallback_spread_percent,
            "reserve_rate": reserve_rate,
            "risk_budget_percent": risk_budget_percent,
            "take_profit_percent": take_profit_percent,
            "minimum_net_return_percent": minimum_net_return_percent,
            "take_profit_r_multiple": take_profit_r_multiple,
            "reentry_cooldown_sessions": reentry_cooldown_sessions,
        },
        "baseline_without_learning_feedback": baseline_metrics,
        "with_learning_feedback": learning_metrics,
        "delta_learning_minus_baseline": deltas,
        "interpretation": (
            "Paired result isolates historical L11 learning feedback. "
            "It is not a comparison of every new formula and does not establish "
            "profitability or justify real-money deployment."
        ),
    }


def run_scenario_comparison(
    csv_path: Path, *, initial_balance: float = 100_000.0,
    commission_rate: float = 0.0005, reserve_rate: float = 0.7,
    risk_budget_percent: float = 1.0, tickers: set[str] | None = None,
) -> dict:
    """Compare exit settings across four minimum net-return gates (virtual only)."""
    exit_scenarios = [
        {"name": f"fixed_{tp:.2f}pct_cd{cd}", "take_profit_percent": tp,
         "take_profit_r_multiple": None, "reentry_cooldown_sessions": cd}
        for tp in (0.15, 0.5, 1.0) for cd in (0, 3)
    ] + [
        {"name": f"{r:g}R_cd{cd}", "take_profit_percent": 0.15,
         "take_profit_r_multiple": r, "reentry_cooldown_sessions": cd}
        for r in (1.0, 1.5) for cd in (0, 3)
    ]
    net_return_thresholds = (0.0, 0.025, 0.05, 0.075)
    scenarios = [
        {
            **exit_scenario,
            "minimum_net_return_percent": threshold,
            "name": f"{exit_scenario['name']}_net{threshold:g}pct",
        }
        for exit_scenario in exit_scenarios
        for threshold in net_return_thresholds
    ]
    rows = []
    dataset = {}
    for scenario in scenarios:
        report = run_replay(
            csv_path, initial_balance=initial_balance,
            commission_rate=commission_rate, reserve_rate=reserve_rate,
            risk_budget_percent=risk_budget_percent, tickers=tickers,
            minimum_net_return_percent=scenario["minimum_net_return_percent"],
            **{
                key: scenario[key] for key in (
                    "take_profit_percent", "take_profit_r_multiple",
                    "reentry_cooldown_sessions",
                )
            },
        )
        dataset = report["dataset"]
        p = report["portfolio"]
        sells = [trade for trade in report["trades"] if trade["side"] == "SELL"]
        wins = sum(trade["realized_pnl"] > 0 for trade in sells)
        rows.append({
            **scenario, "final_equity": p["final_equity"],
            "total_return_pct": p["total_return_pct"],
            "realized_pnl": p["realized_pnl"], "commissions": p["commissions"],
            "max_drawdown": p["max_drawdown"], "max_drawdown_pct": p["max_drawdown_pct"],
            "total_trades": p["total_trades"], "buy_trades": p["buy_trades"],
            "sell_trades": p["sell_trades"], "profitable_sells": wins,
            "losing_sells": sum(trade["realized_pnl"] < 0 for trade in sells),
            "win_rate_pct": wins / len(sells) * 100.0 if sells else 0.0,
            "protected_reserve": p["protected_cash"],
            "open_positions": p["open_positions"], "warnings": p["warnings"],
        })
    return {
        "report_type": "RNB_NET_PROFIT_GATE_SCENARIO_COMPARISON",
        "data_source": "T-Invest API", "execution_mode": "VIRTUAL_ONLY",
        "live_orders_submitted": False, "dataset": dataset,
        "scenario_count": len(rows),
        "exit_scenario_count": len(exit_scenarios),
        "minimum_net_return_thresholds_percent": list(net_return_thresholds),
        "scenarios": rows,
        "selection_note": "No scenario is promoted automatically; compare net equity, drawdown, costs, trade count and missing-quote warnings.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=Path("data/level_01_history.csv"))
    parser.add_argument("--initial-balance", type=float, default=100_000.0)
    parser.add_argument("--commission-rate", type=float, default=0.0005)
    parser.add_argument("--reserve-rate", type=float, default=0.7)
    parser.add_argument("--risk-budget-percent", type=float, default=1.0)
    parser.add_argument("--take-profit-percent", type=float, default=0.15)
    parser.add_argument("--minimum-net-return-percent", type=float, default=0.0,
                        help="Minimum expected net return after round-trip commission, spread and slippage (%)")
    parser.add_argument("--take-profit-r-multiple", type=float, default=None)
    parser.add_argument("--reentry-cooldown-sessions", type=int, default=0)
    parser.add_argument("--comparison-output", type=Path, default=None)
    parser.add_argument("--learning-comparison-output", type=Path, default=None)
    parser.add_argument(
        "--tickers",
        default="",
        help="Optional comma-separated fixed ticker universe; missing symbols fail closed",
    )
    parser.add_argument("--output", type=Path, default=Path("data/historical_portfolio_report.json"))
    args = parser.parse_args()
    if not math.isfinite(args.initial_balance) or args.initial_balance <= 0:
        raise SystemExit("--initial-balance must be finite and positive")
    if not math.isfinite(args.commission_rate) or not 0 <= args.commission_rate <= 1:
        raise SystemExit("--commission-rate must be between 0 and 1")
    if not math.isfinite(args.reserve_rate) or not 0 <= args.reserve_rate <= 1:
        raise SystemExit("--reserve-rate must be between 0 and 1")
    if not math.isfinite(args.risk_budget_percent) or not 0 < args.risk_budget_percent <= 100:
        raise SystemExit("--risk-budget-percent must be in (0, 100]")
    if not math.isfinite(args.take_profit_percent) or not 0.15 <= args.take_profit_percent <= 100:
        raise SystemExit("--take-profit-percent must be in [0.15, 100]")
    if not math.isfinite(args.minimum_net_return_percent) or not 0 <= args.minimum_net_return_percent <= 1:
        raise SystemExit("--minimum-net-return-percent must be finite and in [0, 1]")
    if args.take_profit_r_multiple is not None and (
        not math.isfinite(args.take_profit_r_multiple) or args.take_profit_r_multiple <= 0
    ):
        raise SystemExit("--take-profit-r-multiple must be finite and positive")
    if args.reentry_cooldown_sessions < 0:
        raise SystemExit("--reentry-cooldown-sessions must be non-negative")
    report = run_replay(
        args.csv,
        initial_balance=args.initial_balance,
        commission_rate=args.commission_rate,
        reserve_rate=args.reserve_rate,
        risk_budget_percent=args.risk_budget_percent,
        take_profit_percent=args.take_profit_percent,
        minimum_net_return_percent=args.minimum_net_return_percent,
        take_profit_r_multiple=args.take_profit_r_multiple,
        reentry_cooldown_sessions=args.reentry_cooldown_sessions,
        tickers=(
            {item.strip().upper() for item in args.tickers.split(",") if item.strip()}
            if args.tickers.strip() else None
        ),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.learning_comparison_output is not None:
        learning_comparison = run_learning_feedback_comparison(
            args.csv, initial_balance=args.initial_balance,
            commission_rate=args.commission_rate, reserve_rate=args.reserve_rate,
            risk_budget_percent=args.risk_budget_percent,
            take_profit_percent=args.take_profit_percent,
            minimum_net_return_percent=args.minimum_net_return_percent,
            take_profit_r_multiple=args.take_profit_r_multiple,
            reentry_cooldown_sessions=args.reentry_cooldown_sessions,
            tickers=(
                {item.strip().upper() for item in args.tickers.split(",") if item.strip()}
                if args.tickers.strip() else None
            ),
        )
        args.learning_comparison_output.parent.mkdir(parents=True, exist_ok=True)
        args.learning_comparison_output.write_text(
            json.dumps(learning_comparison, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"LEARNING_FEEDBACK_COMPARISON={args.learning_comparison_output}")

    if args.comparison_output is not None:
        comparison = run_scenario_comparison(
            args.csv, initial_balance=args.initial_balance,
            commission_rate=args.commission_rate, reserve_rate=args.reserve_rate,
            risk_budget_percent=args.risk_budget_percent,
            tickers=(
                {item.strip().upper() for item in args.tickers.split(",") if item.strip()}
                if args.tickers.strip() else None
            ),
        )
        args.comparison_output.parent.mkdir(parents=True, exist_ok=True)
        args.comparison_output.write_text(
            json.dumps(comparison, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"SCENARIO_COMPARISON={args.comparison_output} SCENARIOS={comparison['scenario_count']}")
    p = report["portfolio"]
    print("HISTORICAL_PORTFOLIO_REPLAY=COMPLETED")
    print("EXECUTION_MODE=VIRTUAL_ONLY; LIVE_ORDERS_SUBMITTED=False")
    print(f"DATASET_SYMBOLS={report['dataset']['symbols']} CANDLE_ROWS={report['dataset']['candle_rows']}")
    print(f"INITIAL_BALANCE_RUB={args.initial_balance:.2f}")
    print(f"MINIMUM_NET_RETURN_PERCENT={args.minimum_net_return_percent:.4f}")
    print(f"FINAL_EQUITY_RUB={p['final_equity'] if p['final_equity'] is not None else 'INCOMPLETE'}")
    print(f"TOTAL_RETURN_PCT={p['total_return_pct'] if p['total_return_pct'] is not None else 'INCOMPLETE'}")
    print(f"TRADES={p['total_trades']} BUYS={p['buy_trades']} SELLS={p['sell_trades']}")
    print(f"REALIZED_PNL_RUB={p['realized_pnl']:.2f} COMMISSIONS_RUB={p['commissions']:.2f}")
    print(f"SPENDABLE_CASH_RUB={p['spendable_cash']:.2f} PROTECTED_RESERVE_RUB={p['protected_cash']:.2f}")
    print(f"MAX_DRAWDOWN_RUB={p['max_drawdown'] if p['max_drawdown'] is not None else 'INCOMPLETE'}")
    baseline = report.get("buy_and_hold_baseline", {})
    if baseline.get("available"):
        print(
            "BUY_AND_HOLD_BASELINE="
            f"FINAL_EQUITY_RUB={baseline['final_equity']:.2f} "
            f"TOTAL_RETURN_PCT={baseline['total_return_pct']:.4f} "
            f"MAX_DRAWDOWN_PCT={baseline['max_drawdown_pct']:.4f}"
        )
    else:
        print("BUY_AND_HOLD_BASELINE=UNAVAILABLE")

    diagnostics = p["decision_diagnostics"]
    print(f"DECISION_CANDIDATES={diagnostics.get('candidate_decisions', 0)}")
    print(f"DECISION_ACTION_COUNTS={json.dumps(diagnostics.get('action_counts', {}), ensure_ascii=False, sort_keys=True)}")
    print(f"DECISION_REASON_COUNTS={json.dumps(diagnostics.get('reason_counts', {}), ensure_ascii=False, sort_keys=True)}")
    print(f"DECISION_METRIC_SUMMARY={json.dumps(diagnostics.get('metric_summary', {}), ensure_ascii=False, sort_keys=True)}")
    print(f"DECISION_CONFIDENCE_BREAKDOWN={json.dumps(diagnostics.get('confidence_breakdown_summary', {}), ensure_ascii=False, sort_keys=True)}")

    print(f"REPORT={args.output}")


if __name__ == "__main__":
    main()
