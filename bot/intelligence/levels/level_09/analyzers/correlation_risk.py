import math
from collections.abc import Sequence
from math import sqrt

from bot.intelligence.core.models.analysis_result import AnalyzerResult


def _dated_returns(dates: Sequence, returns: Sequence) -> tuple[dict, bool, int, int]:
    """Pair unique finite observations and report malformed values explicitly."""
    total_count = min(len(dates), len(returns))
    if len(dates) != len(returns):
        return {}, True, 0, max(len(dates), len(returns))

    paired = {}
    invalid_count = 0
    for day, raw_value in zip(dates, returns):
        if isinstance(raw_value, bool):
            invalid_count += 1
            continue
        try:
            value = float(raw_value)
        except (TypeError, ValueError, OverflowError):
            invalid_count += 1
            continue
        if day is None or not math.isfinite(value):
            invalid_count += 1
            continue
        try:
            duplicate = day in paired
        except TypeError:
            invalid_count += 1
            continue
        if duplicate:
            return {}, True, invalid_count, total_count
        try:
            paired[day] = value
        except TypeError:
            invalid_count += 1
    return paired, False, invalid_count, total_count


def _pearson(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 10:
        return None
    left = [pair[0] for pair in pairs]
    right = [pair[1] for pair in pairs]
    left_mean = sum(left) / len(left)
    right_mean = sum(right) / len(right)
    left_delta = [value - left_mean for value in left]
    right_delta = [value - right_mean for value in right]
    denominator = sqrt(sum(value * value for value in left_delta) * sum(value * value for value in right_delta))
    if denominator <= 0 or not math.isfinite(denominator):
        return None
    result = sum(a * b for a, b in zip(left_delta, right_delta)) / denominator
    return result if math.isfinite(result) else None


def analyze(snapshot, level8_result, level6_result) -> AnalyzerResult:
    positions = getattr(snapshot, "portfolio_positions", ())
    if not positions:
        if getattr(snapshot, "portfolio_context_available", False):
            return AnalyzerResult(
                "correlation_risk", 0.0, 0.0,
                {"position_count": 0, "positions_with_valid_history": 0, "weighted_absolute_correlation": 0.0},
                ["portfolio_confirmed_empty", "portfolio_correlation_not_applicable"],
            )
        return AnalyzerResult("correlation_risk", 0.0, 0.0, {"position_count": 0}, ["portfolio_positions_not_available"])

    candidate, candidate_mismatch, candidate_invalid, candidate_total = _dated_returns(
        getattr(snapshot, "historical_return_dates", ()),
        getattr(snapshot, "historical_returns", ()),
    )
    correlations = []
    mismatched_histories = int(candidate_mismatch)
    invalid_observations = candidate_invalid
    total_observations = candidate_total
    history_warnings = list(getattr(snapshot, "historical_return_warnings", ()) or ())
    eligible_positions = 0
    for position in positions:
        if position.get("symbol") == snapshot.symbol:
            continue
        eligible_positions += 1
        if not position.get("market_value_available", True):
            continue
        history_warnings.extend(
            warning for warning in (position.get("historical_return_warnings", ()) or ())
            if isinstance(warning, str) and warning
        )
        held, mismatch, invalid_count, observation_count = _dated_returns(
            position.get("historical_return_dates", ()),
            position.get("historical_returns", ()),
        )
        mismatched_histories += int(mismatch)
        invalid_observations += invalid_count
        total_observations += observation_count
        shared_dates = sorted(set(candidate).intersection(held))
        pairs = [(candidate[day], held[day]) for day in shared_dates]
        correlation = _pearson(pairs)
        try:
            value = float(position.get("market_value", 0.0))
        except (TypeError, ValueError):
            continue
        if correlation is not None and math.isfinite(value) and value > 0:
            correlations.append((abs(correlation), value, len(pairs), position.get("symbol")))

    if not correlations:
        warnings = ["portfolio_correlation_history_insufficient"] + history_warnings
        if mismatched_histories:
            warnings.append("portfolio_return_dates_values_misaligned")
        if invalid_observations:
            warnings.append("portfolio_return_history_invalid_observations")
        return AnalyzerResult(
            "correlation_risk", 0.0, 0.0,
            {"position_count": len(positions), "positions_with_valid_history": 0,
             "misaligned_histories": mismatched_histories,
             "invalid_observations": invalid_observations},
            warnings,
        )
    total_value = sum(value for _, value, _, _ in correlations)
    weighted_correlation = sum(correlation * value for correlation, value, _, _ in correlations) / total_value
    score = max(0.0, min(1.0, weighted_correlation))
    coverage = len(correlations) / max(1, eligible_positions)
    history_confidence = min(1.0, min(count for _, _, count, _ in correlations) / 30.0)
    confidence = min(1.0, coverage * history_confidence)
    warnings = []
    if coverage < 1.0:
        warnings.append("some_portfolio_correlations_unavailable")
    if mismatched_histories:
        warnings.append("portfolio_return_dates_values_misaligned")
        confidence *= max(0.0, 1.0 - mismatched_histories / max(1, len(positions) + 1))
    if invalid_observations:
        warnings.append("portfolio_return_history_invalid_observations")
        invalid_ratio = invalid_observations / max(1, total_observations)
        confidence *= max(0.0, 1.0 - invalid_ratio)
    if history_warnings:
        warnings.extend(history_warnings)
        # Known corrupt histories reduce confidence even when other positions
        # still have enough data to calculate a correlation.
        confidence *= max(0.0, 1.0 - len(set(history_warnings)) / max(1, len(positions) + 1))
    return AnalyzerResult(
        "correlation_risk", score, max(0.0, min(1.0, confidence)),
        {"weighted_absolute_correlation": weighted_correlation,
         "position_correlations": {symbol: correlation for correlation, _, _, symbol in correlations},
         "positions_with_valid_history": len(correlations), "position_count": len(positions),
         "misaligned_histories": mismatched_histories,
         "invalid_observations": invalid_observations},
        warnings,
    )
