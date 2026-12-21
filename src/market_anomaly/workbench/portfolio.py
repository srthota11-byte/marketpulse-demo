"""Long-only whole-share backtest on completed-bar proxies, never brokerage fills."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

CAPITAL = 10_000.0
STRATEGIES = tuple(f"S{i}" for i in range(11))
MATCHED = {"S4": "S3", "S6": "S5", "S10": "S9"}


@dataclass
class Position:
    entered: int
    due: int
    quantity: int
    paid: float
    price: float
    fee: float
    regime: str
    last: float


def rank(panel, origin, policy):
    rows = [(symbol, row) for (j, symbol), row in panel.items() if j == origin]
    reverse = policy in {"S5", "S6"}
    rows = [
        (symbol, row)
        for symbol, row in rows
        if (row["short"] <= -20 if reverse else row["momentum"] >= 10)
    ]
    if policy in {"S7", "S8"}:
        rows = [(s, row) for s, row in rows if row.get("volume_anomaly", False)]
    if policy in {"S4", "S6", "S8"}:
        rows = [(s, r) for s, r in rows if r["scores"]["price-logistic"] >= 0.20]

    def score(row):
        if policy in {"S4", "S6", "S8"}:
            return row["scores"]["price-logistic"]
        if policy == "S9":
            return row["momentum"]
        if policy == "S10":
            return row["momentum"] * row["scores"]["price-logistic"]
        return 0

    return sorted(rows, key=lambda x: (-score(x[1]), x[0]))


def proxy_cost(price, quantity, bps):
    return round(price * quantity * bps / 20000, 2)


class Account:
    def __init__(self, bps, capital=CAPITAL, position_size=2500.0, max_positions=2):
        self.capital = capital
        self.position_size = position_size
        self.max_positions = max_positions
        self.bps = bps
        self.cash = capital
        self.open = {}
        self.ledger = []
        self.marks = []
        self.trades = []

    def reject(self, day, symbol, slot, reason):
        self.ledger.append(
            dict(day=day, symbol=symbol, slot=slot, action="reject", reason=reason, cash=self.cash)
        )

    def enter(self, day, symbol, slot, due, price, budget, regime):
        if symbol in self.open:
            self.reject(day, symbol, slot, "inventory")
            return False
        if not np.isfinite(price) or price <= 0:
            self.reject(day, symbol, slot, "missing entry mark")
            return False
        quantity = int(min(budget, self.cash) / (price * (1 + self.bps / 20000)))
        value = round(price * quantity, 2)
        fee = proxy_cost(price, quantity, self.bps)
        if quantity < 1 or value + fee > self.cash:
            self.reject(day, symbol, slot, "cash or whole-share constraint")
            return False
        self.cash = round(self.cash - value - fee, 2)
        self.open[symbol] = Position(
            slot, due, quantity, value + fee, float(price), fee, regime, float(price)
        )
        self.ledger.append(
            dict(
                day=day,
                symbol=symbol,
                slot=slot,
                due=due,
                action="entry",
                quantity=quantity,
                price=float(price),
                fee=fee,
                cash=self.cash,
                budget=budget,
                regime=regime,
                value=value,
            )
        )
        return True

    def exit_due(self, day, slot, prices, real_exit):
        if not real_exit:
            return
        for symbol in tuple(self.open):
            pos = self.open[symbol]
            if slot < pos.due:
                continue
            price = prices[symbol]
            if not np.isfinite(price):
                self.reject(day, symbol, slot, "missing exit mark")
                continue
            del self.open[symbol]
            value = round(price * pos.quantity, 2)
            fee = proxy_cost(price, pos.quantity, self.bps)
            net = round(value - fee - pos.paid, 2)
            self.cash = round(self.cash + value - fee, 2)
            row = dict(
                day=day,
                symbol=symbol,
                slot=slot,
                action="exit",
                quantity=pos.quantity,
                price=float(price),
                fee=fee,
                cash=self.cash,
                value=value,
                entry=pos.entered,
                planned_exit=pos.due,
                cost_paid=pos.fee + fee,
                regime=pos.regime,
                net=net,
                net_pct=100 * net / pos.paid,
            )
            self.ledger.append(row)
            self.trades.append(row)

    def mark(self, day, slot, prices):
        gross = 0.0
        for symbol, position in self.open.items():
            if np.isfinite(prices[symbol]):
                position.last = float(prices[symbol])
            gross += position.last * position.quantity
        self.marks.append(
            dict(
                day=day,
                slot=slot,
                cash=self.cash,
                gross=round(gross, 2),
                equity=round(self.cash + gross, 2),
                positions=len(self.open),
            )
        )

    def metrics(self):
        values = np.r_[self.capital, [row["equity"] for row in self.marks]]
        returns = np.asarray([r["net_pct"] for r in self.trades])
        wins, losses = returns[returns > 0], returns[returns < 0]
        positive = sum(r["net"] for r in self.trades if r["net"] > 0)
        negative = -sum(r["net"] for r in self.trades if r["net"] < 0)
        dollars = sum(r.get("value", 0) for r in self.ledger)
        utilization = np.array([r["gross"] / r["equity"] for r in self.marks])
        pnl = {}
        for key in ("day", "symbol", "regime"):
            grouped = defaultdict(float)
            for row in self.trades:
                grouped[row[key]] += row["net"]
            pnl[key] = dict(grouped)
        final = None if self.open else float(values[-1])
        margin = float(np.max(1 - values / np.maximum.accumulate(values)))
        return dict(
            initial=self.capital,
            final=final,
            net_return_pct=None if final is None else (final / self.capital - 1) * 100,
            drawdown_pct=margin * 100,
            trades=len(returns),
            win_rate=float(len(wins) / len(returns)) if len(returns) else None,
            average_win_pct=float(wins.mean()) if len(wins) else None,
            average_loss_pct=float(losses.mean()) if len(losses) else None,
            avg_net_trade_pct=float(returns.mean()) if len(returns) else None,
            profit_factor=positive / negative if negative else None,
            turnover=dollars / self.capital,
            capital_utilization=float(utilization.mean()),
            market_exposure=float((utilization > 0).mean()),
            modeled_cost=sum(r.get("fee", 0) for r in self.ledger),
            rejects=sum(r["action"] == "reject" for r in self.ledger),
            unresolved_positions=len(self.open),
            pnl=pnl,
            annualized_return=None,
            sharpe=None,
            sortino=None,
            calmar=None,
        )


def simulate(
    dataset,
    panels,
    symbols,
    policy,
    offset,
    horizon,
    bps,
    matched=None,
    *,
    capital=CAPITAL,
    position_size=2500.0,
    max_positions=2,
    constrain_passive=False,
):
    book = Account(bps, capital, position_size, max_positions)
    first, last = min(dataset), max(dataset)
    previous = None
    for day, matrix in dataset.items():
        if previous and policy not in {"S1", "S2"} and book.open:
            raise ValueError("Unexpected unresolved intraday position at session boundary")
        previous = day
        for slot in range(78):
            prices = {s: matrix[k, slot, 3] for k, s in enumerate(symbols)}
            book.exit_due(day, slot, prices, policy not in {"S1", "S2"} or day == last)
            if policy in {"S1", "S2"} and day == first and slot == 0:
                roster = symbols[-1:] if policy == "S1" else symbols[:-1]
                budget = book.capital / len(roster)
                if constrain_passive:
                    budget = min(budget, book.position_size)
                    roster = roster[: book.max_positions]
                for symbol in roster:
                    book.enter(day, symbol, slot, 77, prices[symbol], budget, "passive")
            if policy not in {"S0", "S1", "S2"}:
                open_signals(book, panels[day], day, slot, prices, policy, offset, horizon, matched)
            book.mark(day, slot, prices)
    return book


def open_signals(book, panel, day, slot, prices, policy, offset, horizon, matched):
    origin = slot - offset
    exit_slot = 77 if horizon == "close" else slot + horizon
    if exit_slot > 77 or exit_slot <= slot or not (origin >= 24 and origin % 3 == 0):
        return
    if matched is not None:
        budgets = matched.get((day, slot), [])
        if not budgets:
            return
        ranking = rank(panel, origin, MATCHED[policy])
    else:
        ranking = rank(panel, origin, policy)
        budgets = [book.position_size] * max(0, book.max_positions - len(book.open))
    for budget in budgets:
        if len(book.open) >= book.max_positions:
            break
        while ranking:
            symbol, row = ranking.pop(0)
            if book.enter(day, symbol, slot, exit_slot, prices[symbol], budget, row["regime"]):
                break


def exposure_slots(book):
    keys = {(row["day"], row["symbol"], row["entry"]) for row in book.trades}
    by_slot = defaultdict(list)
    for row in book.ledger:
        if row["action"] == "entry" and (row["day"], row["symbol"], row["slot"]) in keys:
            by_slot[row["day"], row["slot"]].append(row["budget"])
    return by_slot


def break_even(costs):
    previous = None
    for cost, value in sorted(costs.items()):
        if value is None:
            return None
        if value == 0:
            return dict(bps=cost, estimate="tested zero")
        if previous and previous[1] > 0 > value:
            budget = previous[0] + (cost - previous[0]) * previous[1] / (previous[1] - value)
            return dict(bps=budget, estimate="local linear interpolation")
        if previous is None and value < 0:
            return dict(bps=0, estimate="negative at zero cost")
        previous = cost, value
    return dict(bps=previous[0], estimate="greater than tested maximum") if previous else None
