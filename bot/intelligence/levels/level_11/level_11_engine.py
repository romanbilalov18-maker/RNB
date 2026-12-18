from bot.intelligence.core.models.analysis_result import AnalyzerResult
from bot.intelligence.levels.level_11.analyzers import (
    analyzer_effectiveness,
    learning_confidence,
    level_effectiveness,
    outcome_quality,
    regime_adaptation,
    weight_adaptation,
    bayesian_confidence,
)
from bot.intelligence.levels.level_11.models.learning_observation import LearningObservation
from bot.intelligence.levels.level_11.models.level_11_result import Level11Result


class Level11Engine:
    WEIGHTS = (0.20, 0.20, 0.18, 0.14, 0.14, 0.14)

    def analyze(self, symbol: str, observations: tuple[LearningObservation, ...] = ()) -> Level11Result:
        observations = tuple(observations or ())
        # L11 trains on one canonical forecast horizon. One- and five-session
        # outcomes remain diagnostics and are never mixed into three-session labels.
        forecast_observations = tuple(
            item for item in observations
            if getattr(item, "realized_trade_return", None) is None
            and getattr(item, "outcome_horizon_sessions", None) == 3
        )
        trade_observations = tuple(
            item for item in observations
            if getattr(item, "realized_trade_return", None) is not None
        )
        other_horizon_count = sum(
            1 for item in observations
            if getattr(item, "realized_trade_return", None) is None
            and getattr(item, "outcome_horizon_sessions", None) != 3
        )
        results = (
            outcome_quality.analyze(forecast_observations, trade_observations=trade_observations),
            level_effectiveness.analyze(forecast_observations),
            analyzer_effectiveness.analyze(forecast_observations),
            regime_adaptation.analyze(forecast_observations),
            weight_adaptation.analyze(forecast_observations),
        )
        confidence = learning_confidence.analyze(forecast_observations, results)
        bayesian = bayesian_confidence.analyze(forecast_observations)
        all_results = results + (confidence,)

        # A zero-confidence analyzer has no usable evidence. Exclude it from
        # aggregate score and consistency rather than treating its default
        # score (often 0.0) as a negative learning result.
        available = tuple(
            (result, weight)
            for result, weight in zip(all_results, self.WEIGHTS)
            if result.confidence > 0.0
        )
        available_weight = sum(weight for _, weight in available)
        score = (
            sum(result.score * weight for result, weight in available) / available_weight
            if available_weight > 0.0 else 0.0
        )
        overall_confidence = (
            sum(result.confidence for result, _ in available) / len(available)
            if available else 0.0
        )
        available_scores = [result.score for result, _ in available]
        consistency = (
            1.0 - (max(available_scores) - min(available_scores))
            if available_scores else 0.0
        )
        return Level11Result(
            symbol=symbol,
            score=max(0.0, min(1.0, score)),
            confidence=max(0.0, min(1.0, overall_confidence)),
            consistency=max(0.0, min(1.0, consistency)),
            outcome_quality=results[0].score,
            level_effectiveness=results[1].score,
            analyzer_effectiveness=results[2].score,
            regime_adaptation=results[3].score,
            weight_adaptation=results[4].score,
            learning_confidence=confidence.score,
            sample_count=len(forecast_observations),
            analyzer_results=all_results,
            warnings=tuple(dict.fromkeys(w for result in all_results for w in result.warnings)),
            proposed_level_weights=dict(results[4].metrics.get("proposed_level_weights", {})),
            proposed_analyzer_weights=dict(results[4].metrics.get("proposed_analyzer_weights", {})),
            metadata={
                "version": "1.1",
                "adaptive_weights_are_proposals": True,
                "weights_applied_to_trading": False,
                "proposal_status": results[4].metrics.get("proposal_status", "insufficient_history"),
                "aggregation_excludes_zero_confidence": True,
                "bayesian_confidence_is_diagnostic_only": True,
                "bayesian_confidence": dict(bayesian.metrics),
                "forecast_horizon_sessions": 3,
                "forecast_observation_count": len(forecast_observations),
                "realized_trade_observation_count": len(trade_observations),
                "other_horizon_forecast_observation_count": other_horizon_count,
                "trade_feedback_used_for_predictive_learning": False,
            },
            bayesian_confidence_result=bayesian,
        )
