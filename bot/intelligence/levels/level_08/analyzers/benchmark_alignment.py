import math
from bot.intelligence.core.models.analysis_result import AnalyzerResult


def analyze(snapshot, level7_result) -> AnalyzerResult:
    if not getattr(snapshot, "relative_market_context_available", False):
        return AnalyzerResult(
            "benchmark_alignment", 0.0, 0.0, {},
            ("leave_one_out_market_context_not_available",),
        )
    market_return = getattr(snapshot, "relative_market_return", None)
    sample_count = getattr(snapshot, "relative_market_sample_count", None)
    if (isinstance(market_return, bool) or not isinstance(market_return, (int, float)) or not math.isfinite(market_return)
            or not isinstance(sample_count, int) or isinstance(sample_count, bool) or sample_count < 10):
        return AnalyzerResult("benchmark_alignment", 0.0, 0.0, {"sample_count": sample_count}, ("market_benchmark_not_available",))
    change = snapshot.price_change()
    if isinstance(change, bool) or not isinstance(change, (int, float)) or not math.isfinite(change):
        return AnalyzerResult("benchmark_alignment", 0.0, 0.0, {}, ("asset_return_not_available",))
    relative = change - market_return
    score = max(0.0, min(1.0, 0.5 + relative * 8.0))
    return AnalyzerResult("benchmark_alignment", score, min(1.0, sample_count / 100.0), {"asset_return": change, "market_return": market_return, "relative_return": relative, "sample_count": sample_count, "benchmark": "leave_one_out_tradable_RUB_share_universe"})
