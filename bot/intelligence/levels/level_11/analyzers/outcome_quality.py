from bot.intelligence.core.models.analysis_result import AnalyzerResult


def analyze(observations, *, trade_observations=()) -> AnalyzerResult:
    """Score forecast direction separately from realized virtual-trade P&L."""
    forecast_count = len(observations)
    trade_returns = [
        item.realized_trade_return for item in trade_observations
        if getattr(item, "realized_trade_return", None) is not None
    ]
    trade_metrics = {
        "realized_trade_count": len(trade_returns),
        "realized_trade_win_rate": (
            sum(value > 0 for value in trade_returns) / len(trade_returns)
            if trade_returns else None
        ),
        "mean_realized_trade_return": (
            sum(trade_returns) / len(trade_returns) if trade_returns else None
        ),
        "trade_pnl_is_separate_from_forecast_label": True,
        "realized_trade_feedback_excluded_from_predictive_learning": True,
    }
    if not observations:
        return AnalyzerResult(
            "outcome_quality", 0.0, 0.0,
            {"sample_count": 0, "forecast_horizon_sessions": 3, **trade_metrics},
            ("three_session_forecast_history_not_available",),
        )
    correct_ratio = sum(1 for item in observations if item.correct) / forecast_count
    metrics = {
        "sample_count": forecast_count,
        "forecast_horizon_sessions": 3,
        "forecast_directional_accuracy": correct_ratio,
        **trade_metrics,
    }
    return AnalyzerResult(
        "outcome_quality", correct_ratio, min(1.0, forecast_count / 20.0), metrics
    )
