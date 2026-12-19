from bot.intelligence.core.models.analysis_result import AnalyzerResult


def analyze(observations, analyzer_results) -> AnalyzerResult:
    if not observations:
        return AnalyzerResult("learning_confidence", 0.0, 0.0, {}, ("learning_history_not_available",))
    minimum_trading_samples = 100
    sample_count = len(observations)
    base = min(1.0, sample_count / minimum_trading_samples)
    # Unavailable analyzers carry confidence=0; do not count them as evidence
    # of poor learning quality when estimating confidence in the available set.
    available = [
        item for item in (analyzer_results or ())
        if getattr(item, "confidence", 0.0) > 0.0
    ]
    quality = (
        sum(item.confidence for item in available) / len(available)
        if available else 0.0
    )
    warning = () if sample_count >= minimum_trading_samples else ("learning_history_below_trading_threshold",)
    decision_dates = {
        str(getattr(item, "decision_time", "") or "").split("T", 1)[0]
        for item in observations
        if getattr(item, "decision_time", None)
    }
    return AnalyzerResult(
        "learning_confidence",
        base * quality,
        base if available else 0.0,
        {
            "sample_count": len(observations),
            "minimum_trading_samples": minimum_trading_samples,
            "trading_ready": sample_count >= minimum_trading_samples,
            "distinct_decision_dates": len(decision_dates),
            "available_analyzer_count": len(available),
            "unavailable_analyzers_excluded": True,
        },
        warning,
    )
