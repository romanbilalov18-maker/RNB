from bot.intelligence.core.models.analysis_result import AnalyzerResult
from bot.intelligence.core.models.market_snapshot import MarketSnapshot
from bot.intelligence.levels.level_01.models.level_01_result import Level1Result
from bot.intelligence.levels.level_01.level_01_engine import aggregate as aggregate_level_1, alpha_results
from .analyzers import momentum_structure, price_structure, relative_strength, signal_conflict, trend, volume_flow
from .models.level_02_result import Level2Result


ANALYZERS = (trend, momentum_structure, volume_flow, price_structure, relative_strength, signal_conflict)
WEIGHTS = (0.20, 0.18, 0.18, 0.16, 0.14, 0.14)


class Level2Engine:
    """Compatibility class wrapper for Level 2 analysis."""

    def analyze(self, snapshot: MarketSnapshot, level1: Level1Result) -> Level2Result:
        return analyze(snapshot, level1)


def analyze(snapshot: MarketSnapshot, level1: Level1Result) -> Level2Result:
    """Analyze the snapshot using Level 1 evidence while preserving missingness."""
    if not isinstance(level1, Level1Result):
        if isinstance(level1, (tuple, list)):
            level1_results = tuple(
                result for result in level1 if isinstance(result, AnalyzerResult)
            )
            observed = alpha_results(level1_results)
            confidence = (
                sum(result.confidence for result in observed) / len(observed)
                if observed else 0.0
            )
            consistency = (
                1.0 - (
                    max(result.score for result in observed)
                    - min(result.score for result in observed)
                )
                if observed else 0.0
            )
            level1 = Level1Result(
                symbol=snapshot.symbol,
                score=aggregate_level_1(level1_results),
                confidence=max(0.0, min(1.0, confidence)),
                consistency=max(0.0, min(1.0, consistency)),
                analyzer_results=level1_results,
                warnings=tuple(
                    dict.fromkeys(
                        warning
                        for result in level1_results
                        for warning in result.warnings
                    )
                ),
            )
        else:
            raise TypeError("level1 must be a Level1Result or tuple of AnalyzerResult values")
    if level1.symbol != snapshot.symbol:
        raise ValueError(
            f"Level 1 symbol {level1.symbol!r} does not match snapshot symbol {snapshot.symbol!r}"
        )
    results = tuple(module.analyze(snapshot, level1) for module in ANALYZERS)
    effective_weights = [weight * result.confidence for result, weight in zip(results, WEIGHTS)]
    total_effective_weight = sum(effective_weights)
    score = (
        sum(result.score * weight for result, weight in zip(results, effective_weights)) / total_effective_weight
        if total_effective_weight > 0
        else 0.0
    )
    confidence = sum(result.confidence * weight for result, weight in zip(results, WEIGHTS))
    consistency_result = next(r for r in results if r.analyzer == "signal_conflict")
    consistency = consistency_result.score
    strengths = tuple(r.analyzer for r in results if r.confidence > 0 and r.score >= 0.70)
    weaknesses = tuple(r.analyzer for r in results if r.confidence > 0 and r.score <= 0.30)
    warnings = tuple(dict.fromkeys(
        (*level1.warnings, *(warning for result in results for warning in result.warnings))
    ))
    if total_effective_weight <= 0:
        warnings = tuple(dict.fromkeys((*warnings, "level_02_no_confident_analyzer_results")))
    return Level2Result(
        symbol=snapshot.symbol,
        score=score,
        confidence=confidence,
        consistency=consistency,
        analyzer_results=results,
        strengths=strengths,
        weaknesses=weaknesses,
        warnings=warnings,
        metadata={
            "version": "1.1",
            "weights": dict(zip((r.analyzer for r in results), WEIGHTS)),
            "effective_weights": dict(zip((r.analyzer for r in results), effective_weights)),
            "level1_confidence": level1.confidence,
            "level1_consistency": level1.consistency,
            "relative_strength_source": "snapshot.relative_market_return",
            "signal_conflict_semantics": "score_dispersion_proxy_not_directional_conflict",
        },
    )
