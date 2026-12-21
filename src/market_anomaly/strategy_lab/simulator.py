"""Private research portfolio on the regular-session five-minute replay grid.

Intents are frozen upstream using decision-time features and actual notification
availability. Orders model standing instructions at scheduled opens, closes and
bracket levels. Completed OHLCV reconstructs fill proxies after the fact.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from heapq import heappop, heappush
from itertools import count
from math import isfinite
from typing import Any

from market_anomaly.model import checked_symbol
from market_anomaly.research.contracts import Frame, Segment, Slot, session_slots, utc

# Total elapsed minutes in the illustrative annual borrowing convention.
_YEAR_MINUTES = 365 * 24 * 60
_BAR_INTERVAL = timedelta(minutes=Frame.FIVE.minutes)
_EXECUTION_NOTE = "OHLCV estimates prices only. Spreads, queues and exact fill times are unknown."


@dataclass(frozen=True)
class Bar:
    symbol: str
    session: date
    start: datetime
    end: datetime
    observed_at: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    ingested_at: datetime | None = None

    @property
    def known_at(self) -> datetime:
        """Earliest local use after ingestion when the recorder captured it."""
        return self.ingested_at if self.ingested_at is not None else self.observed_at

    def __post_init__(self) -> None:
        if checked_symbol(self.symbol) != self.symbol:
            raise ValueError("Bar symbol must already be normalized")
        for name in ("start", "end", "observed_at"):
            object.__setattr__(self, name, utc(getattr(self, name)))
        if self.ingested_at is not None:
            object.__setattr__(self, "ingested_at", utc(self.ingested_at))
        prices = (self.open, self.high, self.low, self.close)
        if (
            self.end - self.start != _BAR_INTERVAL
            or not self.end <= self.observed_at <= self.known_at
            or any(not isfinite(price) or price <= 0 for price in prices)
            or self.low > min(self.open, self.close)
            or self.high < max(self.open, self.close)
            or not isfinite(self.volume)
            or self.volume <= 0
        ):
            raise ValueError("Expected a valid, fully observed five-minute bar")


@dataclass(frozen=True)
class Intent:
    """An upstream decision whose timestamp includes notification availability."""

    id: str
    symbol: str
    session: date
    decision_at: datetime
    side: str
    event_id: str
    category: str
    features: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if checked_symbol(self.symbol) != self.symbol or not self.id or not self.event_id:
            raise ValueError("Intent must have a normalized symbol, ID and event ID")
        object.__setattr__(self, "decision_at", utc(self.decision_at))
        if self.side in {"none", "no_trade", "neutral", "abstain"}:
            object.__setattr__(self, "side", "flat")
        if self.side not in {"long", "short", "flat"}:
            raise ValueError("Intent side must be long, short or flat")


@dataclass(frozen=True)
class Config:
    """Fixed notional and exposure as a fraction of initial capital.

    An omitted horizon means regular-session close. A short requires an explicit
    nonnegative annual borrow rate and inclusion in the hypothetical locate list.
    No quoted fill, borrow confirmation, leverage or interest is inferred.
    """

    hold_minutes: int | None = 15
    capital: float = 10_000.0
    notional: float = 1_000.0
    max_positions: int = 5
    max_exposure: float = 1.0
    cost_bps: float = 10
    entry_delay_minutes: int = 0
    stop_loss: float | None = None
    take_profit: float | None = None
    allow_hypothetical_shorts: bool = False
    short_borrow_bps: float | None = None
    short_available_symbols: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.hold_minutes is not None and (
            not isinstance(self.hold_minutes, int)
            or self.hold_minutes <= 0
            or self.hold_minutes % Frame.FIVE.minutes
        ):
            raise ValueError("Hold must be a positive multiple of five minutes, or session close")
        if (
            not all(isfinite(amount) and amount > 0 for amount in (self.capital, self.notional))
            or not isinstance(self.max_positions, int)
            or self.max_positions < 1
            or not 0 < self.max_exposure <= 1
            or not isinstance(self.entry_delay_minutes, int)
            or self.entry_delay_minutes < 0
        ):
            raise ValueError("Invalid portfolio limits or entry delay")
        for cost in (self.cost_bps, self.short_borrow_bps):
            if cost is not None and (not isfinite(cost) or cost < 0):
                raise ValueError("Cost assumptions must be finite and nonnegative")
        for threshold in (self.stop_loss, self.take_profit):
            if threshold is not None and not 0 < threshold < 1:
                raise ValueError("Bracket distances must be fractions between zero and one")
        if any(checked_symbol(symbol) != symbol for symbol in self.short_available_symbols):
            raise ValueError("Hypothetical locate symbols must already be normalized")


@dataclass(frozen=True)
class _Exit:
    at: datetime
    price: float
    reason: str
    price_field: str | None
    observed_at: datetime
    known_at: datetime


@dataclass(frozen=True)
class _Outcome:
    exit: _Exit | None
    marks: list[tuple[datetime, Bar]]
    excursions: tuple[float, float]
    uncertainties: list[str]


@dataclass
class _Position:
    trade: dict[str, Any]
    mark: float
    marked_at: datetime


def _grid(session: date) -> tuple[Slot, ...]:
    return session_slots(session, Frame.FIVE, Segment.REGULAR)


def _bar_index(bars: Iterable[Bar]) -> dict[tuple[str, datetime], Bar]:
    index: dict[tuple[str, datetime], Bar] = {}
    for bar in sorted(bars, key=lambda item: (item.known_at, item.observed_at)):
        if not any(bar.start == slot.start and bar.end == slot.end for slot in _grid(bar.session)):
            raise ValueError("Execution bars must align with the regular exchange-session calendar")
        key = (bar.symbol, bar.start)
        prior = index.get(key)
        if prior is None:
            index[key] = bar
        elif (
            prior.known_at == bar.known_at and prior.observed_at == bar.observed_at and bar != prior
        ):
            raise ValueError(f"Conflicting first observations for {bar.symbol} at {bar.start}")
    return index


def _direction(side: str) -> int:
    return -1 if side == "short" else 1


def _hit(bar: Bar, stop: float | None, take: float | None, sign: int) -> _Exit | None:
    adverse = bar.low if sign == 1 else bar.high
    favorable = bar.high if sign == 1 else bar.low
    if stop is not None and sign * (bar.open - stop) <= 0:
        return _Exit(bar.start, bar.open, "stop_gap", "open", bar.observed_at, bar.known_at)
    if take is not None and sign * (bar.open - take) >= 0:
        # No modeled price improvement beyond a resting limit.
        return _Exit(bar.start, take, "take_gap", "open", bar.observed_at, bar.known_at)
    stop_hit = stop is not None and sign * (adverse - stop) <= 0
    take_hit = take is not None and sign * (favorable - take) >= 0
    if stop_hit and stop is not None:
        reason = "stop_first_ambiguous" if take_hit else "stop_loss"
        return _Exit(bar.end, stop, reason, None, bar.observed_at, bar.known_at)
    if take_hit and take is not None:
        return _Exit(bar.end, take, "take_profit", None, bar.observed_at, bar.known_at)
    return None


def _outcome(
    bars: Mapping[tuple[str, datetime], Bar],
    entry: Bar,
    slots: tuple[Slot, ...],
    config: Config,
    side: str,
) -> _Outcome:
    sign = _direction(side)
    stop = entry.open * (1 - sign * config.stop_loss) if config.stop_loss else None
    take = entry.open * (1 + sign * config.take_profit) if config.take_profit else None
    marks = []
    minimum, maximum = entry.open, entry.open
    uncertainties = []
    exit_fill = None
    bracket = stop is not None or take is not None
    bracket_proof_at = entry.known_at
    for slot in slots:
        bar = bars.get((entry.symbol, slot.start))
        if bar is None:
            uncertainties.append(f"Missing complete bar at {slot.start.isoformat()}")
            if bracket:
                uncertainties.append("Bracket order outcome is unknown after a missing bar")
                break
            continue
        bracket_proof_at = max(bracket_proof_at, bar.known_at)
        trigger = _hit(bar, stop, take, sign)
        if trigger is not None:
            exit_fill = _Exit(
                trigger.at,
                trigger.price,
                trigger.reason,
                trigger.price_field,
                trigger.observed_at,
                bracket_proof_at,
            )
            minimum = min(minimum, bar.open, trigger.price)
            maximum = max(maximum, bar.open, trigger.price)
            uncertainties.append("Exit-bar excursions use only the opening print and fill proxy")
            if trigger.price_field is None:
                uncertainties.append("Intrabar exit time is bounded by the displayed bar end")
            if trigger.reason == "stop_first_ambiguous":
                uncertainties.append("Stop and take levels both touched. Modeled the stop first")
            break
        minimum = min(minimum, bar.low)
        maximum = max(maximum, bar.high)
        known_at = bracket_proof_at if bracket else max(entry.known_at, bar.known_at)
        marks.append((known_at, bar))
        if slot == slots[-1]:
            exit_fill = _Exit(
                bar.end,
                bar.close,
                "session_close" if config.hold_minutes is None else "fixed_horizon",
                "close",
                bar.observed_at,
                bracket_proof_at if bracket else max(entry.known_at, bar.known_at),
            )
    if exit_fill is None:
        uncertainties.append("Exit unavailable. Collateral remains reserved for this simulation")
    favorable = maximum if sign == 1 else minimum
    adverse = minimum if sign == 1 else maximum
    return _Outcome(
        exit_fill,
        marks,
        (sign * (favorable / entry.open - 1), sign * (adverse / entry.open - 1)),
        uncertainties,
    )


def _benchmark(
    bars: Mapping[tuple[str, datetime], Bar], entry: Bar, exit_fill: _Exit, sign: int
) -> tuple[float | None, str | None]:
    if exit_fill.price_field is None:
        return None, "SPY match unavailable for an intrabar exit with unknown execution time"
    finish_at = exit_fill.at
    if exit_fill.price_field == "close":
        finish_at -= _BAR_INTERVAL
    first = bars.get(("SPY", entry.start))
    last = bars.get(("SPY", finish_at))
    if first is None or last is None:
        return None, "SPY match missing an exact entry or exit bar"
    return sign * (getattr(last, exit_fill.price_field) / first.open - 1), None


def _stamp(at: datetime | None) -> str | None:
    return at.isoformat() if at is not None else None


def _json_features(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_features(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_features(item) for item in value]
    if isinstance(value, float) and not isfinite(value):
        return None
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError(f"Intent features contain a value with unsupported type {type(value).__name__}")


def _intent_row(intent: Intent, eligible: datetime | None) -> dict[str, Any]:
    return {
        "intent_id": intent.id,
        "event_id": intent.event_id,
        "symbol": intent.symbol,
        "session": intent.session.isoformat(),
        "category": intent.category,
        "side": intent.side,
        "decision_at": _stamp(intent.decision_at),
        "eligible_at": _stamp(eligible),
        "features": _json_features(intent.features),
    }


def _trade_row(
    intent: Intent,
    entry: Bar,
    target: datetime,
    outcome: _Outcome,
    bars: Mapping[tuple[str, datetime], Bar],
    config: Config,
) -> dict[str, Any]:
    fill = outcome.exit
    trade = {
        **_intent_row(intent, entry.start),
        "status": "closed" if fill is not None else "unresolved",
        "entry_at": _stamp(entry.start),
        "entry_price": entry.open,
        "entry_observed_at": _stamp(entry.observed_at),
        "entry_known_at": _stamp(entry.known_at),
        "planned_exit_at": _stamp(target),
        "exit_at": _stamp(fill.at) if fill else None,
        "exit_observed_at": _stamp(fill.observed_at) if fill else None,
        "exit_known_at": _stamp(fill.known_at) if fill else None,
        "exit_price": fill.price if fill else None,
        "exit_reason": fill.reason if fill else "missing_exit_evidence",
        "notional": config.notional,
        "gross_return": None,
        "net_return": None,
        "gross_pnl": None,
        "net_pnl": None,
        "cost": None,
        "transaction_cost": None,
        "borrow_cost": None,
        "benchmark_gross_return": None,
        "benchmark_net_return": None,
        "benchmark_relative_return": None,
        "maximum_favorable_excursion": outcome.excursions[0],
        "maximum_adverse_excursion": outcome.excursions[1],
        "uncertainties": [_EXECUTION_NOTE, *outcome.uncertainties],
    }
    if intent.side == "short":
        trade["uncertainties"].append(
            "Short locate and annual borrow cost are hypothetical. Margin liquidation is unmodeled"
        )
    if fill is not None:
        sign = _direction(intent.side)
        gross = sign * (fill.price / entry.open - 1)
        elapsed_minutes = (fill.at - entry.start).total_seconds() / 60
        borrow_bps = (config.short_borrow_bps or 0) if sign == -1 else 0
        borrow = borrow_bps / 10_000 * elapsed_minutes / _YEAR_MINUTES
        fees = config.cost_bps / 10_000
        net = gross - fees - borrow
        trade.update(
            gross_return=gross,
            net_return=net,
            gross_pnl=config.notional * gross,
            net_pnl=config.notional * net,
            cost=config.notional * (fees + borrow),
            transaction_cost=config.notional * fees,
            borrow_cost=config.notional * borrow,
        )
        benchmark, reason = _benchmark(bars, entry, fill, sign)
        if benchmark is not None:
            benchmark_net = benchmark - fees - borrow
            if intent.side == "short":
                trade["uncertainties"].append("Matched SPY uses the same short cost assumption")
            trade.update(
                benchmark_gross_return=benchmark,
                benchmark_net_return=benchmark_net,
                benchmark_relative_return=net - benchmark_net,
            )
        if reason is not None:
            trade["uncertainties"].append(reason)
    return trade


def _metrics(
    trades: list[dict[str, Any]],
    curve: list[dict[str, Any]],
    config: Config,
    utilization: float,
) -> dict[str, Any]:
    capital = config.capital
    closed = [trade for trade in trades if trade["status"] == "closed"]
    matched = [trade for trade in closed if trade["benchmark_net_return"] is not None]
    returns = [trade["net_return"] for trade in closed]
    gains = [value for value in returns if value > 0]
    losses = [value for value in returns if value < 0]
    average_gain = sum(gains) / len(gains) if gains else None
    average_loss = sum(losses) / len(losses) if losses else None
    gross = sum(trade["gross_pnl"] for trade in closed)
    net = sum(trade["net_pnl"] for trade in closed)
    complete = len(trades) == len(closed)
    high_water, drawdown = capital, 0.0
    for point in curve:
        high_water = max(high_water, point["equity"])
        drawdown = max(drawdown, (high_water - point["equity"]) / high_water)
    turnover = config.notional * (
        len(trades) + sum(trade["exit_price"] / trade["entry_price"] for trade in closed)
    )
    return {
        "entered_count": len(trades),
        "trade_count": len(closed),
        "unresolved_count": len(trades) - len(closed),
        "portfolio_complete": complete,
        "independent_sessions": len({trade["session"] for trade in closed}),
        "matched_trade_count": len(matched),
        "gross_pnl": gross,
        "net_pnl": net,
        "gross_return": gross / capital if complete else None,
        "net_return": net / capital if complete else None,
        "benchmark_gross_return": sum(
            trade["benchmark_gross_return"] * config.notional for trade in matched
        )
        / capital
        if matched
        else None,
        "benchmark_net_return": sum(
            trade["benchmark_net_return"] * config.notional for trade in matched
        )
        / capital
        if matched
        else None,
        "benchmark_relative_return": sum(
            trade["benchmark_relative_return"] * config.notional for trade in matched
        )
        / capital
        if matched
        else None,
        "win_rate": len(gains) / len(closed) if closed else None,
        "average_gain": average_gain,
        "average_loss": average_loss,
        "expectancy": sum(returns) / len(closed) if closed else None,
        "profit_factor": sum(gains) / -sum(losses) if losses else None,
        "payoff_ratio": average_gain / -average_loss if average_gain and average_loss else None,
        "max_drawdown": drawdown,
        "turnover": turnover / capital,
        "capital_utilization": utilization,
    }


def simulate(
    bars: Iterable[Bar],
    intents: Iterable[Intent],
    config: Config,
) -> dict[str, Any]:
    """Run a receipt-aware, capital-reserved replay without altering source evidence.

    A signal attempts the first full scheduled bar after eligibility. A missing
    bar ends the unpriced attempt at that bar's scheduled close. During the
    attempt it consumes capacity like any other commitment to avoid retroactively
    reallocating funds between simultaneous orders. No fill is assumed from an
    unpriced attempt. Cash from exits is released after the required observations
    are available.
    Simultaneous exits are settled before entries at the same clock timestamp.
    """
    bar_index = _bar_index(bars)
    orders = sorted(
        intents,
        key=lambda item: (item.decision_at, item.session, item.symbol, item.event_id, item.id),
    )
    if len({item.id for item in orders}) != len(orders):
        raise ValueError("Each intent ID must be unique")
    rejected, trades, curve = [], [], []
    event_queue = []
    sequence = count()

    def schedule(at: datetime, priority: int, action: str, payload: Any = None) -> None:
        heappush(event_queue, (at, priority, next(sequence), action, payload))

    # Include full regular-session time in utilization, including quiet/no-trade days.
    sessions = {bar.session for bar in bar_index.values()} | {item.session for item in orders}
    for day in sorted(sessions):
        slots = _grid(day)
        if slots:
            schedule(slots[0].start, 0, "market_open")
            schedule(slots[-1].end, 0, "market_close")

    for intent in orders:
        start_eligible = intent.decision_at + timedelta(minutes=config.entry_delay_minutes)
        slots = tuple(slot for slot in _grid(intent.session) if slot.start >= start_eligible)
        if intent.side == "flat":
            rejected.append({**_intent_row(intent, None), "reason": "abstain"})
        elif not slots:
            rejected.append({**_intent_row(intent, None), "reason": "no_full_regular_entry_bar"})
        else:
            schedule(slots[0].start, 3, "entry", (intent, slots))

    active: dict[str, _Position] = {}
    unpriced: set[str] = set()
    event_ids: set[str] = set()
    entry_fee = config.notional * config.cost_bps / 20_000
    reserve = config.notional + 2 * entry_fee
    balance = config.capital
    regular_session = False
    reserved_seconds = total_seconds = 0.0
    previous_at = None
    while event_queue:
        at, _, _, action, payload = heappop(event_queue)
        if regular_session and previous_at is not None:
            duration = (at - previous_at).total_seconds()
            total_seconds += duration
            reserved_seconds += duration * (len(active) + len(unpriced)) * config.notional
        previous_at = at
        if action == "market_open":
            regular_session = True
        elif action == "market_close":
            regular_session = False
        elif action == "settle":
            trade = active.pop(payload).trade
            balance += trade["net_pnl"]
        elif action == "cancel_unpriced":
            unpriced.remove(payload)
        elif action == "mark":
            symbol, intent_id, bar = payload
            position = active.get(symbol)
            if (
                position is not None
                and position.trade["intent_id"] == intent_id
                and bar.end > position.marked_at
            ):
                position.mark = bar.close
                position.marked_at = bar.end
        elif action == "entry":
            intent, slots = payload
            target = (
                at + timedelta(minutes=config.hold_minutes)
                if config.hold_minutes is not None
                else slots[-1].end
            )
            entry = bar_index.get((intent.symbol, at))
            committed = len(active) + len(unpriced)
            reason = None
            if intent.event_id in event_ids:
                reason = "repeated_event"
            elif intent.side == "short" and not config.allow_hypothetical_shorts:
                reason = "shorts_disabled"
            elif intent.side == "short" and (
                config.short_borrow_bps is None
                or intent.symbol not in config.short_available_symbols
            ):
                reason = "short_locate_or_borrow_cost_missing"
            elif target > slots[-1].end:
                reason = "holding_window_outside_session"
            elif intent.symbol in active or intent.symbol in unpriced:
                reason = "symbol_position_already_open"
            elif committed >= config.max_positions:
                reason = "position_limit"
            elif (committed + 1) * config.notional > config.capital * config.max_exposure:
                reason = "exposure_limit"
            elif (committed + 1) * reserve > balance + 1e-9:
                reason = "insufficient_unreserved_capital"
            elif entry is None:
                reason = "missing_first_entry_bar"
                unpriced.add(intent.symbol)
                schedule(slots[0].end, 1, "cancel_unpriced", intent.symbol)
            event_ids.add(intent.event_id)
            if reason is not None:
                rejected.append({**_intent_row(intent, at), "reason": reason})
            else:
                assert entry is not None
                until = tuple(slot for slot in slots if slot.end <= target)
                outcome = _outcome(bar_index, entry, until, config, intent.side)
                trade = _trade_row(intent, entry, target, outcome, bar_index, config)
                trades.append(trade)
                active[intent.symbol] = _Position(trade, entry.open, entry.start)
                if outcome.exit is not None:
                    schedule(outcome.exit.known_at, 1, "settle", intent.symbol)
                for known_at, bar in outcome.marks:
                    schedule(known_at, 2, "mark", (intent.symbol, intent.id, bar))
        if event_queue and event_queue[0][0] == at:
            continue
        mark_pnl = sum(
            config.notional
            * _direction(position.trade["side"])
            * (position.mark / position.trade["entry_price"] - 1)
            for position in active.values()
        )
        curve.append(
            {
                "at": _stamp(at),
                "equity": balance + mark_pnl - len(active) * entry_fee,
                "available_cash": balance - (len(active) + len(unpriced)) * reserve,
                "open_positions": len(active),
                "unpriced_entry_attempts": len(unpriced),
                "reserved_notional": (len(active) + len(unpriced)) * config.notional,
            }
        )
    utilization = reserved_seconds / (total_seconds * config.capital) if total_seconds else 0.0
    return {
        "trades": trades,
        "rejected": sorted(rejected, key=lambda row: (row["decision_at"], row["intent_id"])),
        "equity_curve": curve,
        "metrics": _metrics(trades, curve, config, utilization),
    }
