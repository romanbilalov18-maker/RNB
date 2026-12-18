from dataclasses import dataclass, field
import math
from uuid import uuid4

from bot.models import VirtualPosition, VirtualTrade


@dataclass(frozen=True)
class PositionPerformance:
    ticker: str
    quantity: int
    average_price: float
    market_price: float
    invested_value: float
    current_value: float
    unrealized_pnl: float
    unrealized_return_pct: float
    estimated_sell_commission: float
    net_if_sold_now: float
    net_return_pct_if_sold_now: float


@dataclass(frozen=True)
class PortfolioStatistics:
    total_trades: int
    buy_trades: int
    sell_trades: int
    profitable_trades: int
    losing_trades: int
    win_rate_pct: float
    best_realized_trade: float
    worst_realized_trade: float
    average_profitable_trade: float
    average_losing_trade: float
    gross_profit: float
    gross_loss: float
    profit_factor: float | None
    expectancy_per_exit: float
    total_realized_pnl: float
    total_commissions: float
    current_equity: float
    total_pnl: float
    total_return_pct: float
    peak_equity: float
    max_drawdown: float
    max_drawdown_pct: float


@dataclass
class VirtualPortfolio:
    """Persistent virtual portfolio used for paper trading."""

    initial_balance: float
    commission_rate: float = 0.0005
    cash: float | None = None
    positions: dict[str, VirtualPosition] = field(default_factory=dict)
    trades: list[VirtualTrade] = field(default_factory=list)
    realized_pnl: float = 0.0
    commissions: float = 0.0
    protected_cash: float = 0.0
    profit_reserve_rate: float = 0.7

    def __post_init__(self) -> None:
        for name, value in (
            ("initial_balance", self.initial_balance),
            ("commission_rate", self.commission_rate),
            ("profit_reserve_rate", self.profit_reserve_rate),
            ("protected_cash", self.protected_cash),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(f"{name} must be a finite number")
        if self.initial_balance <= 0:
            raise ValueError("initial_balance must be positive")
        if not 0.0 <= self.commission_rate < 1.0:
            raise ValueError("commission_rate must be in [0, 1)")
        if not 0.0 <= self.profit_reserve_rate <= 1.0:
            raise ValueError("profit_reserve_rate must be between 0 and 1")
        if self.protected_cash < 0:
            raise ValueError("protected_cash must be non-negative")
        if self.cash is None:
            self.cash = self.initial_balance

        # State loaded from SQLite is just as untrusted as constructor input.
        # Reject corrupt/non-finite account values before they can authorize buys.
        for name, value in (
            ("cash", self.cash),
            ("realized_pnl", self.realized_pnl),
            ("commissions", self.commissions),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(f"{name} must be a finite number")
        if self.cash < 0:
            raise ValueError("cash must be non-negative")
        if self.commissions < 0:
            raise ValueError("commissions must be non-negative")

    def buy(
        self, ticker: str, quantity: int, price: float, timestamp,
        reason: str = "BUY accepted by PositionSizer",
    ) -> VirtualTrade:
        self._validate_order(ticker, quantity, price)
        gross = quantity * price
        commission = gross * self.commission_rate
        total = gross + commission
        if total > self.cash:
            raise ValueError("insufficient virtual cash")
        position = self.positions.get(ticker)
        is_new_position = position is None
        if position is None:
            position = VirtualPosition(ticker, 0, 0.0)
            self.positions[ticker] = position
        had_complete_fee_basis = (
            is_new_position or position.entry_commission_per_share is not None
        )
        old_value = position.quantity * position.average_price
        old_fee_total = (
            position.quantity * position.entry_commission_per_share
            if position.entry_commission_per_share is not None else 0.0
        )
        position.quantity += quantity
        position.average_price = (old_value + gross) / position.quantity
        position.entry_commission_per_share = (
            (old_fee_total + commission) / position.quantity
            if had_complete_fee_basis else None
        )
        if position.trade_episode_id is None:
            position.trade_episode_id = uuid4().hex
        self.cash -= total
        self.commissions += commission
        trade = VirtualTrade(
            timestamp, ticker, "BUY", quantity, price, commission, 0.0,
            reason=reason, entry_price=price, reserve_transfer=0.0,
            trade_episode_id=position.trade_episode_id,
        )
        self.trades.append(trade)
        return trade

    def sell(
        self, ticker: str, quantity: int, price: float, timestamp,
        reason: str = "not recorded",
    ) -> VirtualTrade:
        self._validate_order(ticker, quantity, price)
        position = self.positions.get(ticker)
        if position is None or quantity > position.quantity:
            raise ValueError("insufficient virtual position")
        gross = quantity * price
        commission = gross * self.commission_rate
        # A legacy open position has no persisted historical entry-fee basis.
        # Keep the legacy accounting fallback for its P&L, but do not label that
        # estimate as an actual historical fee in predictive training.
        actual_entry_commission = (
            quantity * position.entry_commission_per_share
            if position.entry_commission_per_share is not None else None
        )
        entry_commission_for_accounting = (
            actual_entry_commission
            if actual_entry_commission is not None
            else quantity * position.average_price * self.commission_rate
        )
        if position.trade_episode_id is None:
            position.trade_episode_id = uuid4().hex
        realized_pnl = (
            quantity * (price - position.average_price)
            - commission - entry_commission_for_accounting
        )
        # Move a fixed share of net realized profit into a protected reserve.
        # It is removed from spendable cash immediately and never included in
        # the cash available to PositionSizer.
        reserve_transfer = max(realized_pnl, 0.0) * self.profit_reserve_rate
        self.cash += gross - commission - reserve_transfer
        self.protected_cash += reserve_transfer
        self.realized_pnl += realized_pnl
        self.commissions += commission
        position.quantity -= quantity
        if position.quantity == 0:
            del self.positions[ticker]
        trade = VirtualTrade(
            timestamp, ticker, "SELL", quantity, price, commission, realized_pnl,
            reason=reason, entry_price=position.average_price,
            reserve_transfer=reserve_transfer,
            trade_episode_id=position.trade_episode_id,
            entry_commission=actual_entry_commission,
        )
        self.trades.append(trade)
        return trade

    def equity(self, market_prices: dict[str, float]) -> float:
        """Return complete mark-to-market equity; fail closed on missing/invalid quotes."""
        value, missing = self.equity_with_available_prices(market_prices)
        if missing:
            raise ValueError(f"missing or invalid market price for {', '.join(missing)}")
        return value

    def equity_with_available_prices(
        self, market_prices: dict[str, float]
    ) -> tuple[float, tuple[str, ...]]:
        """Return cash plus positions with valid quotes and list unvalued positions.

        The partial value is diagnostic/conservative only; it must never be
        presented as complete equity or used to authorize trades at stale prices.
        """
        value = float(self.cash) + float(self.protected_cash)
        missing = []
        for ticker, position in self.positions.items():
            price = market_prices.get(ticker)
            if (
                not isinstance(price, (int, float))
                or isinstance(price, bool)
                or not math.isfinite(price)
                or price <= 0
            ):
                missing.append(ticker)
                continue
            value += position.quantity * float(price)
        return value, tuple(sorted(missing))

    def position_performance(self, market_prices: dict[str, float]) -> list[PositionPerformance]:
        """Return mark-to-market performance for every open position."""
        result = []

        for ticker, position in self.positions.items():
            market_price = market_prices.get(ticker)
            if (
                not isinstance(market_price, (int, float))
                or isinstance(market_price, bool)
                or not math.isfinite(market_price)
                or market_price <= 0
            ):
                # Unpriced holdings are reported separately by the caller; never
                # invent a mark-to-market value for them.
                continue

            invested = position.quantity * position.average_price
            current = position.quantity * market_price
            unrealized = current - invested
            sell_commission = current * self.commission_rate
            entry_fee_per_share = position.entry_commission_per_share
            entry_commission = (
                position.quantity * entry_fee_per_share
                if isinstance(entry_fee_per_share, (int, float))
                and not isinstance(entry_fee_per_share, bool)
                and math.isfinite(entry_fee_per_share)
                and entry_fee_per_share >= 0
                else invested * self.commission_rate
            )
            net_if_sold = unrealized - sell_commission - entry_commission

            result.append(
                PositionPerformance(
                    ticker=ticker,
                    quantity=position.quantity,
                    average_price=position.average_price,
                    market_price=market_price,
                    invested_value=invested,
                    current_value=current,
                    unrealized_pnl=unrealized,
                    unrealized_return_pct=unrealized / invested * 100.0,
                    estimated_sell_commission=sell_commission,
                    net_if_sold_now=net_if_sold,
                    net_return_pct_if_sold_now=net_if_sold / invested * 100.0,
                )
            )

        return result

    def accounting_reconciliation(
        self,
        market_prices: dict[str, float],
        *,
        initial_protected_cash: float = 0.0,
        tolerance: float = 1e-6,
    ) -> dict:
        """Reconcile marked equity, commission ledger and protected reserve.

        The equity identity uses realized net P&L plus unrealized gross P&L,
        then removes entry fees still attached to open shares. If a legacy
        holding has no persisted entry-fee basis or any holding lacks a valid
        mark, equity reconciliation is unavailable rather than guessed.
        Trade-ledger checks assume the supplied trade history is complete.
        """
        for name, value in (("initial_protected_cash", initial_protected_cash),
                            ("tolerance", tolerance)):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0):
                raise ValueError(f"{name} must be a finite non-negative number")

        actual_equity, missing = self.equity_with_available_prices(market_prices)
        unrealized_gross = 0.0
        open_entry_commission = 0.0
        missing_entry_fee_basis = []
        for ticker, position in self.positions.items():
            price = market_prices.get(ticker)
            if (not isinstance(price, (int, float)) or isinstance(price, bool)
                    or not math.isfinite(price) or price <= 0):
                continue
            unrealized_gross += position.quantity * (float(price) - position.average_price)
            fee_per_share = position.entry_commission_per_share
            if (isinstance(fee_per_share, bool) or not isinstance(fee_per_share, (int, float))
                    or not math.isfinite(fee_per_share) or fee_per_share < 0):
                missing_entry_fee_basis.append(ticker)
            else:
                open_entry_commission += position.quantity * fee_per_share

        equity_available = not missing and not missing_entry_fee_basis
        expected_equity = (
            self.initial_balance + self.realized_pnl + unrealized_gross
            - open_entry_commission
            if equity_available else None
        )
        equity_difference = actual_equity - expected_equity if equity_available else None

        trade_commissions = sum(trade.commission for trade in self.trades)
        commission_difference = trade_commissions - self.commissions
        commission_matches = abs(commission_difference) <= tolerance

        unknown_reserve_transfers = [
            index for index, trade in enumerate(self.trades)
            if trade.side == "SELL" and trade.reserve_transfer is None
        ]
        expected_protected_cash = (
            initial_protected_cash + sum(
                trade.reserve_transfer or 0.0
                for trade in self.trades if trade.side == "SELL"
            )
            if not unknown_reserve_transfers else None
        )
        reserve_difference = (
            self.protected_cash - expected_protected_cash
            if expected_protected_cash is not None else None
        )
        return {
            "equity": {
                "status": ("unavailable" if not equity_available else
                           "matched" if abs(equity_difference) <= tolerance else "mismatch"),
                "actual": actual_equity if not missing else None,
                "expected": expected_equity,
                "difference": equity_difference,
                "unrealized_gross_pnl": unrealized_gross if not missing else None,
                "open_entry_commission": open_entry_commission if not missing_entry_fee_basis else None,
                "missing_market_prices": list(missing),
                "missing_entry_fee_basis": sorted(missing_entry_fee_basis),
            },
            "commissions": {
                "status": "matched" if commission_matches else "mismatch",
                "trade_ledger_total": trade_commissions,
                "portfolio_total": self.commissions,
                "difference": commission_difference,
            },
            "protected_reserve": {
                "status": ("unavailable" if unknown_reserve_transfers else
                           "matched" if abs(reserve_difference) <= tolerance else "mismatch"),
                "expected": expected_protected_cash,
                "actual": self.protected_cash,
                "difference": reserve_difference,
                "unknown_sell_transfer_trade_indices": unknown_reserve_transfers,
            },
        }

    def closed_trade_episode_ids(self) -> set[str]:
        """Return holding lifecycle IDs that have exits and no remaining position."""
        open_ids = {
            position.trade_episode_id
            for position in self.positions.values()
            if position.trade_episode_id
        }
        exited_ids = {
            trade.trade_episode_id
            for trade in self.trades
            if trade.side == "SELL" and trade.trade_episode_id
        }
        return exited_ids - open_ids

    def statistics(
        self,
        current_equity: float,
        equity_history: list[float] | None = None,
    ) -> PortfolioStatistics:
        """Return cumulative trading and equity statistics."""
        sells = [trade for trade in self.trades if trade.side == "SELL"]
        buys = [trade for trade in self.trades if trade.side == "BUY"]

        # New records are aggregated by holding lifecycle, not by partial fill.
        # Still-open episodes are excluded until the position is fully closed.
        open_episode_ids = {
            position.trade_episode_id
            for position in self.positions.values()
            if position.trade_episode_id
        }
        episode_pnl: dict[str, float] = {}
        legacy_exit_pnl: list[float] = []
        for trade in sells:
            if trade.trade_episode_id:
                episode_pnl[trade.trade_episode_id] = (
                    episode_pnl.get(trade.trade_episode_id, 0.0) + trade.realized_pnl
                )
            else:
                # Legacy records cannot be reliably regrouped. Keep their old
                # per-exit semantics rather than guessing their lifecycle.
                legacy_exit_pnl.append(trade.realized_pnl)
        closed_outcomes = [
            pnl for episode_id, pnl in episode_pnl.items()
            if episode_id not in open_episode_ids
        ] + legacy_exit_pnl
        profitable = [pnl for pnl in closed_outcomes if pnl > 0]
        losing = [pnl for pnl in closed_outcomes if pnl < 0]
        gross_profit = sum(profitable)
        gross_loss = -sum(losing)
        # None represents an undefined/infinite ratio when there are no losses.
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else None
        expectancy_per_exit = (
            sum(closed_outcomes) / len(closed_outcomes)
            if closed_outcomes else 0.0
        )

        history = list(equity_history or [])
        if not history:
            history = [self.initial_balance]
        if not history or history[-1] != current_equity:
            history.append(current_equity)

        peak = history[0]
        max_drawdown = 0.0
        max_drawdown_pct = 0.0
        for value in history:
            peak = max(peak, value)
            drawdown = peak - value
            drawdown_pct = drawdown / peak * 100.0 if peak else 0.0
            max_drawdown = max(max_drawdown, drawdown)
            max_drawdown_pct = max(max_drawdown_pct, drawdown_pct)

        total_pnl = current_equity - self.initial_balance

        return PortfolioStatistics(
            total_trades=len(self.trades),
            buy_trades=len(buys),
            sell_trades=len(sells),
            profitable_trades=len(profitable),
            losing_trades=len(losing),
            win_rate_pct=(len(profitable) / len(closed_outcomes) * 100.0) if closed_outcomes else 0.0,
            best_realized_trade=max(closed_outcomes, default=0.0),
            worst_realized_trade=min(closed_outcomes, default=0.0),
            average_profitable_trade=(
                sum(profitable) / len(profitable)
                if profitable
                else 0.0
            ),
            average_losing_trade=(
                sum(losing) / len(losing)
                if losing
                else 0.0
            ),
            gross_profit=gross_profit,
            gross_loss=gross_loss,
            profit_factor=profit_factor,
            expectancy_per_exit=expectancy_per_exit,
            total_realized_pnl=self.realized_pnl,
            total_commissions=self.commissions,
            current_equity=current_equity,
            total_pnl=total_pnl,
            total_return_pct=total_pnl / self.initial_balance * 100.0,
            peak_equity=peak,
            max_drawdown=max_drawdown,
            max_drawdown_pct=max_drawdown_pct,
        )

    def _validate_order(self, ticker: str, quantity: int, price: float) -> None:
        if not isinstance(ticker, str) or not ticker.strip():
            raise ValueError("ticker must not be empty")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("quantity must be a positive integer")
        if (
            not isinstance(price, (int, float))
            or isinstance(price, bool)
            or not math.isfinite(price)
            or price <= 0
        ):
            raise ValueError("price must be a finite positive number")
