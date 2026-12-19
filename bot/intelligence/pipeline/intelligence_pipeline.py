import math

from bot.intelligence.core.models.market_snapshot import MarketSnapshot
from bot.intelligence.levels.level_01.level_01_engine import (
    aggregate as aggregate_level_01,
    alpha_results as level_01_alpha_results,
    analyze as analyze_level_01,
    risk_results as level_01_risk_results,
)
from bot.intelligence.levels.level_01.models.level_01_result import Level1Result
from bot.intelligence.levels.level_02.level_02_engine import analyze as analyze_level_02
from bot.intelligence.levels.level_03.level_03_engine import analyze as analyze_level_03
from bot.intelligence.levels.level_04.level_04_engine import Level4Engine
from bot.intelligence.levels.level_05.level_05_engine import Level5Engine
from bot.intelligence.levels.level_06.level_06_engine import Level6Engine
from bot.intelligence.levels.level_07.level_07_engine import Level7Engine
from bot.intelligence.levels.level_08.level_08_engine import Level8Engine
from bot.intelligence.levels.level_09.level_09_engine import Level9Engine
from bot.intelligence.levels.level_10.level_10_engine import Level10Engine
from bot.intelligence.levels.level_11.level_11_engine import Level11Engine
from bot.intelligence.levels.level_11.models.learning_observation import LearningObservation
from bot.intelligence.levels.level_12.level_12_engine import Level12Engine
from bot.intelligence.levels.level_13.level_13_engine import Level13Engine
from bot.intelligence.levels.level_14.level_14_engine import Level14Engine
from bot.intelligence.levels.level_15.level_15_engine import Level15Engine
from .intelligence_result import IntelligenceResult


def _bounded(value: float) -> float:
    """Clamp finite scores to [0, 1]; invalid numeric values fail closed to 0."""
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(numeric):
        return 0.0
    return max(0.0, min(1.0, numeric))


def _overall_consistency(level10_result) -> float:
    """Use L10's cross-level agreement, not L15 analyzer-score spread."""
    return _bounded(float(level10_result.cross_level_agreement))


class IntelligencePipeline:
    """Run Levels 1-15 without trading side effects."""
    def __init__(self, learning_observations: tuple[LearningObservation, ...] = ()) -> None:
        self.learning_observations = learning_observations
        self.level_04, self.level_05, self.level_06 = Level4Engine(), Level5Engine(), Level6Engine()
        self.level_07, self.level_08, self.level_09 = Level7Engine(), Level8Engine(), Level9Engine()
        self.level_10 = Level10Engine()
        self.level_11, self.level_12 = Level11Engine(), Level12Engine()
        self.level_13, self.level_14, self.level_15 = Level13Engine(), Level14Engine(), Level15Engine()

    def analyze(self, snapshot: MarketSnapshot) -> IntelligenceResult:
        a = analyze_level_01(snapshot)
        alpha = level_01_alpha_results(a)
        risk = level_01_risk_results(a)
        alpha_confidence = (
            sum(result.confidence for result in alpha) / len(alpha)
            if alpha else 0.0
        )
        alpha_consistency = (
            1.0 - (max(result.score for result in alpha) - min(result.score for result in alpha))
            if alpha else 0.0
        )
        risk_diagnostics = {
            result.analyzer: {
                "score": result.score,
                "confidence": result.confidence,
                "metrics": result.metrics,
                "warnings": result.warnings,
            }
            for result in risk
        }
        l1 = Level1Result(
            snapshot.symbol,
            aggregate_level_01(a),
            _bounded(alpha_confidence),
            _bounded(alpha_consistency),
            a,
            tuple(result.analyzer for result in alpha if result.score >= 0.70),
            tuple(result.analyzer for result in alpha if result.score <= 0.30),
            tuple(dict.fromkeys(warning for result in a for warning in result.warnings)),
            {
                "version": "1.1",
                "score_semantics": "directional_attractiveness_only",
                "alpha_analyzers": ["price", "momentum"],
                "participation_diagnostics": ["volume"],
                "participation_diagnostics": ["volume"],
                "risk_execution_analyzers": ["volatility", "liquidity"],
                "alpha_observed_analyzers": [result.analyzer for result in alpha],
                "risk_diagnostics": risk_diagnostics,
                "volume_is_not_directional_alpha": True,
                "data_quality_is_not_an_alpha_input": True,
            },
        )
        l2 = analyze_level_02(snapshot, l1); l3 = analyze_level_03(snapshot, l2)
        l4 = self.level_04.analyze(snapshot, l3); l5 = self.level_05.analyze(snapshot, l2, l3, l4)
        l6 = self.level_06.analyze(snapshot, l5); l7 = self.level_07.analyze(snapshot, l3, l4, l5, l6)
        l8 = self.level_08.analyze(snapshot, l3, l4, l7); l9 = self.level_09.analyze(snapshot, l5, l6, l8)
        l10 = self.level_10.analyze(snapshot, l5, l6, l7, l8, l9); l11 = self.level_11.analyze(snapshot.symbol, self.learning_observations)
        l12 = self.level_12.analyze(snapshot, l4, l7, l10); l13 = self.level_13.analyze(snapshot, l6, l7, l10, l12)
        l14 = self.level_14.analyze(l6, l10, l12, l13); l15 = self.level_15.analyze(l6, l10, l11, l12, l13, l14)
        levels = (l1, l2, l3, l4, l5, l6, l7, l8, l9, l10, l11, l12, l13, l14, l15)
        warnings = tuple(dict.fromkeys(warning for level in levels for warning in level.warnings))
        strengths = tuple(dict.fromkeys(list(l15.strengths) + list(l14.strengths) + list(l10.strengths) + list(l9.strengths) + list(l8.strengths)))
        weaknesses = tuple(dict.fromkeys(list(l15.weaknesses) + list(l14.weaknesses) + list(l10.weaknesses) + list(l9.weaknesses) + list(l8.weaknesses)))
        return IntelligenceResult(
            snapshot.symbol, l1, l2, l3, l4, l5, l6, l7, l8, l9, l10, l11, l12, l13, l14, l15,
            l15.score, l15.confidence, _overall_consistency(l10), strengths, weaknesses, warnings,
            {
                "version": "1.4",
                "levels": 15,
                "learning_samples": len(self.learning_observations),
                "overall_consistency_source": "L10.cross_level_agreement",
                "level1_score_semantics": "directional_attractiveness_only",
                "level1_risk_diagnostics": "separate_from_alpha_score",
            },
        )
