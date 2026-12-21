"""Versioned portfolio, baseline, and signal quality evaluation."""

from collections import defaultdict
from dataclasses import asdict, replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

from .policies import (
    BASELINE_MAXIMUM_AGE_MINUTES,
    BASELINES,
    COMMON,
    COSTS,
    DELAYS,
    HORIZON,
    LIQUIDITY_FLOOR,
    MOMENTUM_FLOOR,
    RULES,
    SEED,
    OpportunityIndex,
    decisions,
)
from .protocol import Window, chronological, confidence, sample_plan, walk_forward
from .simulator import Config, simulate

SCHEMA = "marketpulse-strategy-lab-v1"
PROTOCOL = "phase15-v1"
LIMITATIONS = [
    "Exploratory evidence from inspected sessions cannot validate a strategy.",
    "IEX five-minute OHLCV gives execution proxies. Quotes, queue, spread and borrow are unknown.",
    "The 15-minute horizon was selected using earlier exploratory results.",
    "Results use fixed $1,000 allocations. Overlapping alerts are not independent evidence.",
    "SPY exposure is matched to filled buy-all windows with available benchmark data.",
    "Random and simple momentum use the same opportunity times, liquidity floor and exit rule.",
    "Confidence intervals describe mean session return and require at least 20 complete sessions.",
]
BASE_CONFIG = Config(hold_minutes=HORIZON)
SCENARIOS = {**{rule.id: rule.label for rule in RULES}, **BASELINES}
NEW_YORK = ZoneInfo("America/New_York")


def specification(short_symbols=()):
    engine = Path(__file__).parent
    modules = ("__main__", "evaluate", "inputs", "policies", "protocol", "simulator")
    fingerprint = sha256(b"".join((engine / f"{module}.py").read_bytes() for module in modules))
    return {
        "version": PROTOCOL,
        "implementation_sha256": fingerprint.hexdigest(),
        "candidate_common_requirements": COMMON,
        "baseline_settings": {
            "random_seed": SEED,
            "liquidity_floor": LIQUIDITY_FLOOR,
            "prior_bar_maximum_age_minutes": BASELINE_MAXIMUM_AGE_MINUTES,
            "momentum_floor": MOMENTUM_FLOOR,
        },
        "config": asdict(BASE_CONFIG),
        "cost_sweep_bps": COSTS,
        "delay_sweep_minutes": DELAYS,
        "hypothetical_locate_list": sorted(short_symbols),
        "illustrative_annual_short_borrow_bps": 300 if short_symbols else None,
        "rules": [
            {
                "id": rule.id,
                "label": rule.label,
                "categories": sorted(rule.categories),
                "requirements": rule.requirements,
            }
            for rule in RULES
        ],
        "baselines": BASELINES,
    }


def _session_returns(trades, dates, capital):
    pnl = dict.fromkeys(dates, 0.0)
    incomplete = set()
    for trade in trades:
        if trade["net_pnl"] is None:
            incomplete.add(trade["session"])
        else:
            pnl[trade["session"]] += trade["net_pnl"]
    return [value / capital for date, value in pnl.items() if date not in incomplete]


def _describe(groups, capital):
    rows = []
    for category, trades in sorted(groups.items()):
        closed = [trade for trade in trades if trade["net_return"] is not None]
        matched = [
            trade["benchmark_relative_return"]
            for trade in closed
            if trade["benchmark_relative_return"] is not None
        ]
        rows.append(
            {
                "category": category,
                "count": len(trades),
                "resolved": len(closed),
                "net_return": sum(trade["net_pnl"] for trade in closed) / capital,
                "mean_trade_return": mean(trade["net_return"] for trade in closed)
                if closed
                else None,
                "mean_matched_excess": mean(matched) if matched else None,
                "sessions": len({trade["session"] for trade in trades}),
            }
        )
    return rows


BUCKETS = {
    "score": ((70, 85), ("<70", "70–84.99", "≥85")),
    "relative_volume": ((1, 2), ("<1×", "1–2×", "≥2×")),
    "recent_price_change": ((-0.002, 0.002), ("Down", "Near flat", "Up")),
    "acceleration": ((-0.001, 0.001), ("Falling", "Near flat", "Rising")),
    "volatility": ((0.002, 0.005), ("<0.2%", "0.2–0.5%", "≥0.5%")),
    "dollar_volume": ((25_000, 100_000), ("<$25k", "$25k–100k", "≥$100k")),
    "market_return": ((-0.001, 0.001), ("Down", "Near flat", "Up")),
    "relative_return": ((-0.002, 0.002), ("Lagged SPY", "Near SPY", "Led SPY")),
    "freshness_seconds": ((60, 180), ("<60 s", "60–180 s", "≥180 s")),
    "catalyst_available": ((1,), ("No causal cached item", "Causal cached item")),
    "time_of_day": ((630, 840), ("Before 10:30 ET", "10:30–14:00 ET", "After 14:00 ET")),
}


def _signal_study(trades, capital):
    report = {}
    for feature, (edges, labels) in BUCKETS.items():
        groups = defaultdict(list)
        for trade in trades:
            if feature == "time_of_day":
                local = datetime.fromisoformat(trade["decision_at"]).astimezone(NEW_YORK)
                value = local.hour * 60 + local.minute
            else:
                value = trade["features"].get(feature)
            bucket = "Unknown" if value is None else labels[sum(value >= edge for edge in edges)]
            groups[bucket].append(trade)
        report[feature] = _describe(groups, capital)
    return report


def _spy_baseline(source, bars, config):
    """Mark concurrently matched SPY sleeves at observed closes and liquidate at matched exits."""
    matched_fields = ("benchmark_gross_return", "benchmark_net_return")
    trades = [
        dict(
            trade,
            symbol="SPY",
            **{
                "source_symbol": trade["symbol"],
                "entry_price": None,
                "exit_price": None,
                "gross_return": trade[matched_fields[0]],
                "net_return": trade[matched_fields[1]],
                "gross_pnl": trade["notional"] * trade[matched_fields[0]],
                "net_pnl": trade["notional"] * trade[matched_fields[1]],
                "benchmark_relative_return": 0.0,
                "maximum_favorable_excursion": None,
                "maximum_adverse_excursion": None,
                "uncertainties": ["Matched SPY OHLCV sleeve with illustrative costs"],
            },
        )
        for trade in source["trades"]
        if trade["benchmark_net_return"] is not None
    ]
    starts, ends, observed = {}, {}, defaultdict(list)
    for bar in sorted((bar for bar in bars if bar.symbol == "SPY"), key=lambda bar: bar.known_at):
        starts.setdefault(bar.start.isoformat(), bar)
        ends.setdefault(bar.end.isoformat(), bar)
        observed[bar.session.isoformat()].append(bar)
    for trade in trades:
        entry = starts.get(trade["entry_at"])
        exit_bar = ends.get(trade["exit_at"])
        if entry and exit_bar:
            trade["entry_price"], trade["exit_price"] = entry.open, exit_bar.close
            trade["entry_observed_at"] = entry.observed_at.isoformat()
            trade["exit_observed_at"] = exit_bar.observed_at.isoformat()
            trade["entry_known_at"] = entry.known_at.isoformat()
            trade["exit_known_at"] = max(entry.known_at, exit_bar.known_at).isoformat()
    equity, peak, drawdown = [], config.capital, 0.0
    by_day = defaultdict(list)
    for trade in trades:
        by_day[trade["session"]].append(trade)
    settled = 0.0
    for day, day_trades in sorted(by_day.items()):
        stamps = {trade[field] for trade in day_trades for field in ("entry_at", "exit_known_at")}
        stamps.update(bar.known_at.isoformat() for bar in observed[day])
        for stamp in sorted(stamps):
            known = next(
                (bar for bar in reversed(observed[day]) if bar.known_at.isoformat() <= stamp),
                None,
            )
            total, open_positions = config.capital + settled, 0
            for trade in day_trades:
                if trade["exit_known_at"] <= stamp:
                    total += trade["net_pnl"]
                elif trade["entry_at"] <= stamp:
                    open_positions += 1
                    if (
                        known
                        and trade["entry_price"]
                        and known.start.isoformat() >= trade["entry_at"]
                    ):
                        total += trade["notional"] * (known.close / trade["entry_price"] - 1)
                    total -= trade["cost"] / 2
            equity.append({"at": stamp, "equity": total, "open_positions": open_positions})
            peak = max(total, peak)
            drawdown = max(drawdown, (peak - total) / peak)
        settled += sum(trade["net_pnl"] for trade in day_trades)
    gross = sum(trade["gross_pnl"] for trade in trades)
    gains = [trade["net_return"] for trade in trades if trade["net_return"] > 0]
    losses = [trade["net_return"] for trade in trades if trade["net_return"] < 0]
    average_gain, average_loss = mean(gains) if gains else None, mean(losses) if losses else None
    metrics = {
        **source["metrics"],
        "entered_count": len(trades),
        "trade_count": len(trades),
        "unresolved_count": 0,
        "portfolio_complete": True,
        "gross_pnl": gross,
        "net_pnl": settled,
        "gross_return": gross / config.capital,
        "net_return": settled / config.capital,
        "independent_sessions": len(by_day),
        "matched_trade_count": len(trades),
        "benchmark_relative_return": 0.0 if trades else None,
        "win_rate": len(gains) / len(trades) if trades else None,
        "average_gain": average_gain,
        "average_loss": average_loss,
        "expectancy": settled / config.notional / len(trades) if trades else None,
        "profit_factor": sum(gains) / -sum(losses) if losses else None,
        "payoff_ratio": average_gain / -average_loss if gains and losses else None,
        "max_drawdown": drawdown,
        "turnover": sum(trade["notional"] * (2 + trade["gross_return"]) for trade in trades)
        / config.capital,
        "capital_utilization": source["metrics"]["capital_utilization"]
        if len(trades) == source["metrics"]["entered_count"]
        else None,
    }
    return {"trades": trades, "rejected": [], "equity_curve": equity, "metrics": metrics}


def _partition(role, inputs, short_symbols):
    dates = [item.session.isoformat() for item in inputs]
    bars = [bar for item in inputs for bar in item.bars]
    alerts = [alert for item in inputs for alert in item.alerts]
    universe = sorted({bar.symbol for bar in bars})
    opportunities = OpportunityIndex(bars)
    variants = sorted({(cost, 0) for cost in COSTS} | {(10, delay) for delay in DELAYS})
    all_results = {}
    for strategy, label in SCENARIOS.items():
        side_options = {}
        if short_symbols and strategy == "direction":
            side_options = {
                "allow_hypothetical_shorts": True,
                "short_available_symbols": short_symbols,
                "short_borrow_bps": 300,
            }
        intents, abstentions = decisions(strategy, alerts, opportunities, universe)
        runs = {}
        for cost, delay in variants:
            config = replace(BASE_CONFIG, cost_bps=cost, entry_delay_minutes=delay, **side_options)
            if strategy == "spy":
                result = _spy_baseline(all_results["buy-all"][1][(cost, delay)], bars, config)
            else:
                result = simulate(bars, intents, config)
            runs[cost, delay] = result
        primary = runs[10, 0]
        returns = _session_returns(primary["trades"], dates, BASE_CONFIG.capital)
        metrics = primary["metrics"]
        metrics.update(
            sessions=len(dates),
            maximum_drawdown=metrics["max_drawdown"],
            confidence_interval=confidence(returns) if metrics["portfolio_complete"] else None,
        )
        categories = defaultdict(list)
        for trade in primary["trades"]:
            categories[trade["category"]].append(trade)
            trade["benchmark_return"] = trade["benchmark_net_return"]
        report = {
            "id": strategy,
            "label": label,
            "partition": role,
            **primary,
            "rejected": abstentions + primary["rejected"]
            if strategy != "spy"
            else primary["rejected"],
            "by_category": _describe(categories, BASE_CONFIG.capital),
            "sample_plan": sample_plan(returns),
            "sensitivity": [
                {
                    "cost_bps": cost,
                    "net_return": runs[cost, 0]["metrics"]["net_return"],
                    "trades": runs[cost, 0]["metrics"]["trade_count"],
                    "config": asdict(replace(BASE_CONFIG, cost_bps=cost, **side_options)),
                }
                for cost in COSTS
            ],
            "delay_sensitivity": [
                {
                    "delay_minutes": delay,
                    "net_return": runs[10, delay]["metrics"]["net_return"],
                    "trades": runs[10, delay]["metrics"]["trade_count"],
                    "config": asdict(
                        replace(BASE_CONFIG, entry_delay_minutes=delay, **side_options)
                    ),
                }
                for delay in DELAYS
            ],
        }
        all_results[strategy] = (report, runs)
    return [result for result, _ in all_results.values()]


def evaluate(inputs, roles, *, evidence, short_symbols=(), unlock_holdout=False):
    if any(
        getattr(item, "evidence", None) == "retrospective"
        and evidence == "prospective"
        or getattr(item, "evidence", None) == "synthetic"
        and evidence != "synthetic"
        for item in inputs
        if isinstance(getattr(item, "evidence", None), str)
    ):
        raise ValueError("Replay evidence cannot be promoted to independently observed data")
    chronological_inputs = {item.session: item for item in inputs}
    windows = [
        Window(item.session, item.opens_at, item.closes_at, roles[item.session]) for item in inputs
    ]
    groups, purged = chronological(
        windows, synthetic=evidence == "synthetic", unlock_holdout=unlock_holdout
    )
    results, signal_quality = [], {}
    for role, windows in groups.items():
        if windows:
            rows = _partition(
                role, [chronological_inputs[window.session] for window in windows], short_symbols
            )
            results.extend(rows)
            buy = next(row for row in rows if row["id"] == "buy-all")
            signal_quality[role] = _signal_study(buy["trades"], BASE_CONFIG.capital)
    folds = []
    for past, block in walk_forward(groups["development"], groups["validation"]):
        rows = _partition(
            "validation", [chronological_inputs[row.session] for row in block], short_symbols
        )
        folds.append(
            {
                "prior_sessions": [row.session.isoformat() for row in past],
                "forward_sessions": [row.session.isoformat() for row in block],
                "metrics": {row["id"]: row["metrics"] for row in rows},
            }
        )
    return {
        "schema": SCHEMA,
        "evidence": evidence,
        "sessions": [row.session.isoformat() for rows in groups.values() for row in rows],
        "results": results,
        "protocol": specification(short_symbols),
        "partitions": {
            role: [row.session.isoformat() for row in rows] for role, rows in groups.items()
        },
        "purged_sessions": [day.isoformat() for day in purged],
        "walk_forward": folds,
        "signal_quality": signal_quality,
        "limitations": LIMITATIONS,
    }
