from bot.intelligence.core.models.analysis_result import AnalyzerResult


WEIGHTS = {
    "conviction": 0.25,
    "agreement": 0.25,
    "confidence_quality": 0.20,
    "risk_adjusted": 0.20,
    "warning_impact": 0.10,
}


def analyze(conviction, agreement, confidence_quality, risk_adjusted, warning_impact):
    results = {
        "conviction": conviction,
        "agreement": agreement,
        "confidence_quality": confidence_quality,
        "risk_adjusted": risk_adjusted,
        "warning_impact": warning_impact,
    }
    effective_weights = {
        key: WEIGHTS[key] * max(0.0, min(1.0, result.confidence))
        for key, result in results.items()
    }
    total_effective = sum(effective_weights.values())
    score = (
        sum(results[key].score * weight for key, weight in effective_weights.items()) / total_effective
        if total_effective > 0.0 else 0.0
    )
    confidence = sum(
        WEIGHTS[key] * max(0.0, min(1.0, result.confidence))
        for key, result in results.items()
    ) / sum(WEIGHTS.values())
    return AnalyzerResult(
        "decision_readiness",
        score,
        confidence,
        {
            "effective_weights": effective_weights,
            "available_analyzers": [key for key, weight in effective_weights.items() if weight > 0.0],
            "excluded_analyzers": [key for key, weight in effective_weights.items() if weight <= 0.0],
        },
    )
