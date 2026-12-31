from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Iterable


@dataclass(frozen=True)
class TradingDecision:
    ticker: str
    action: str
    reason: str
    score: float | None = None
    confidence: float | None = None
    consistency: float | None = None


class DecisionEngine:
    """Convert L1-L15 aggregate metrics into recommendations, without execution."""

    def __init__(
        self,
        min_buy_score: float = 0.60,
        min_confidence: float = 0.50,
        min_consistency: float = 0.50,
        max_sell_score: float = 0.30,
        min_sell_confidence: float = 0.60,
        min_learning_samples: int = 100,
    ) -> None:
        values = {
            "min_buy_score": min_buy_score,
            "min_confidence": min_confidence,
            "min_consistency": min_consistency,
            "max_sell_score": max_sell_score,
            "min_sell_confidence": min_sell_confidence,
        }
        for name, value in values.items():
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be a finite number between 0 and 1")
        if max_sell_score >= min_buy_score:
            raise ValueError("max_sell_score must be below min_buy_score")
        if (
            isinstance(min_learning_samples, bool)
            or not isinstance(min_learning_samples, int)
            or min_learning_samples < 0
        ):
            raise ValueError("min_learning_samples must be a non-negative integer")

        self.min_buy_score = min_buy_score
        self.min_confidence = min_confidence
        self.min_consistency = min_consistency
        self.max_sell_score = max_sell_score
        self.min_sell_confidence = min_sell_confidence
        self.min_learning_samples = min_learning_samples

    @staticmethod
    def _evidence_warning(intelligence) -> str | None:
        """Return the first warning that proves new-entry evidence is incomplete."""
        warnings = getattr(intelligence, "warnings", ()) or ()
        if isinstance(warnings, str):
            warnings = (warnings,)
        forbidden_fragments = (
            "missing",
            "not_available",
            "unavailable",
            "insufficient",
            "invalid",
            "partial_inputs",
            "symbol_mismatch",
            "context_not_available",
        )
        for warning in warnings:
            text = str(warning).strip()
            if text and any(fragment in text for fragment in forbidden_fragments):
                return text
        return None

    def _learning_sample_count(self, intelligence) -> int | None:
        level11 = getattr(intelligence, "level_11", None)
        if level11 is None:
            return None
        value = getattr(level11, "sample_count", None)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        return value

    @staticmethod
    def _metrics(intelligence) -> tuple[float, float, float] | None:
        if intelligence is None:
            return None
        try:
            raw_values = (
                intelligence.overall_score,
                intelligence.overall_confidence,
                intelligence.overall_consistency,
            )
            # bool is a subclass of int in Python (float(True) == 1.0).
            # Treating a malformed boolean as a perfect metric could authorize BUY.
            if any(isinstance(value, bool) for value in raw_values):
                return None
            score, confidence, consistency = (float(value) for value in raw_values)
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None
        values = (score, confidence, consistency)
        if not all(math.isfinite(value) and 0.0 <= value <= 1.0 for value in values):
            return None
        return values

    def decide(self, ticker: str, intelligence, *, is_held: bool = False) -> TradingDecision:
        metrics = self._metrics(intelligence)
        if metrics is None:
            return TradingDecision(ticker, "WAIT", "нет корректного результата Intelligence")

        score, confidence, consistency = metrics
        common = {
            "score": score,
            "confidence": confidence,
            "consistency": consistency,
        }

        evidence_warning = self._evidence_warning(intelligence)
        if evidence_warning is not None and not is_held:
            return TradingDecision(
                ticker,
                "WAIT",
                f"неполные или недостоверные данные: {evidence_warning}",
                **common,
            )
        if is_held and evidence_warning is not None:
            return TradingDecision(
                ticker,
                "HOLD",
                f"продажа отложена из-за неполных или недостоверных данных: {evidence_warning}",
                **common,
            )

        # A SELL is only a recommendation. PositionManager remains authoritative
        # for actual virtual exits; this class never submits or executes orders.
        if is_held:
            if score <= self.max_sell_score and confidence >= self.min_sell_confidence:
                return TradingDecision(
                    ticker,
                    "SELL",
                    "слабый сигнал Intelligence; требуется проверка существующими правилами PositionManager",
                    **common,
                )
            return TradingDecision(
                ticker, "HOLD", "сигнал Intelligence не подтверждает продажу", **common
            )

        if confidence < self.min_confidence:
            return TradingDecision(
                ticker, "WAIT", "недостаточная уверенность", **common
            )
        if consistency < self.min_consistency:
            return TradingDecision(
                ticker, "WAIT", "недостаточная согласованность уровней", **common
            )
        learning_samples = self._learning_sample_count(intelligence)
        if learning_samples is None:
            return TradingDecision(
                ticker,
                "WAIT",
                "нет достоверного количества зрелых обучающих наблюдений L11",
                **common,
            )
        if learning_samples < self.min_learning_samples:
            return TradingDecision(
                ticker,
                "WAIT",
                f"недостаточно зрелых обучающих наблюдений L11: {learning_samples}/{self.min_learning_samples}",
                **common,
            )
        if score >= self.min_buy_score:
            return TradingDecision(
                ticker, "BUY", "пройдены пороги оценки, уверенности и согласованности", **common
            )
        return TradingDecision(
            ticker, "WAIT", "оценка ниже порога покупки", **common
        )

    def evaluate(
        self,
        intelligence_results: Mapping[str, object],
        held_tickers: Iterable[str] = (),
    ) -> dict[str, TradingDecision]:
        held = set(held_tickers)
        return {
            ticker: self.decide(ticker, result, is_held=ticker in held)
            for ticker, result in intelligence_results.items()
        }
