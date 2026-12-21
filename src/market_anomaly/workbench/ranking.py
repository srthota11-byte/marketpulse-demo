"""Synthetic daily ranking, purged evaluation, and whole-share portfolio replay."""

import hashlib
from pathlib import Path
from time import perf_counter

import numpy as np

from market_anomaly.model import calendar

from .portfolio import Account

HOLD = 5
SEED = 2803
SYMBOLS = tuple(f"SIM-{i:02d}" for i in range(1, 13)) + ("SIM-INDEX",)
FIT = slice(20, 85)
TUNE = slice(91, 115)
SCORE = slice(121, 151)
LAST = 156
DAYS = 157


def fixture():
    rng = np.random.default_rng(SEED)
    market = rng.normal(0.00025, 0.007, (DAYS, 1))
    shocks = rng.normal(0, 0.012, (DAYS, len(SYMBOLS)))
    returns = market + shocks + np.r_[np.zeros_like(shocks[:1]), shocks[:-1]] * 0.22
    returns[:, -1] = market[:, 0]
    close = np.round(np.linspace(35, 117, len(SYMBOLS)) * np.exp(np.cumsum(returns, axis=0)), 2)
    opened = np.round(np.vstack([close[0], close[:-1]]) * np.exp(0.26 * returns), 2)
    volumes = np.rint(480_000 * np.exp(11 * abs(returns) + rng.normal(0, 0.24, returns.shape)))
    dates = tuple(d.date().isoformat() for d in calendar().sessions_window("2024-01-02", DAYS))
    return dates, opened, close, volumes


def features(close, volume):
    """Each row uses only its current close and preceding completed sessions."""
    columns = np.full((len(close), len(SYMBOLS) - 1, 7), np.nan)
    for i in range(20, len(close)):
        trail = close[i - 20 : i + 1]
        log_returns = np.diff(np.log(trail), axis=0)
        momentum = close[i] / trail[0] - 1
        strength = momentum[:-1] - momentum[-1]
        order = np.argsort(np.argsort(momentum[:-1], kind="stable"), kind="stable")
        columns[i] = np.column_stack(
            (
                log_returns[-1, :-1],
                close[i, :-1] / close[i - 5, :-1] - 1,
                momentum[:-1],
                log_returns[:, :-1].std(axis=0),
                strength,
                order / (len(order) - 1),
                volume[i, :-1] / np.median(volume[i - 20 : i, :-1], axis=0),
            )
        )
    return columns


def targets(opened):
    move = opened[1 + HOLD :, :-1] / opened[1:-HOLD, :-1] - 1
    return move - move.mean(axis=1, keepdims=True)


def ranks(row):
    # Average tie ranks keep constant-score regressions from producing artificial IC.
    _, labels, counts = np.unique(row, return_inverse=True, return_counts=True)
    return (counts.cumsum() - (counts - 1) / 2)[labels]


def quality(prediction, actual, count):
    ics, precision, excess, ndcg = [], [], [], []
    for p, a in zip(prediction, actual, strict=True):
        pr, ar = ranks(p), ranks(a)
        ics.append(float(np.corrcoef(pr, ar)[0, 1]) if pr.std() and ar.std() else 0.0)
        top = np.argsort(-p, kind="stable")[:count]
        realized = np.argsort(-a, kind="stable")[:count]
        precision.append(np.isin(top, realized).mean())
        excess.append(a[top].mean() - a.mean())
        relevance = 2.0 ** np.maximum(np.ceil(ar / len(a) * 5) - 1, 0) - 1
        weights = 1 / np.log2(np.arange(2, count + 2))
        ideal = weights @ relevance[realized]
        ndcg.append(weights @ relevance[top] / ideal if ideal else 0.0)
    return {
        "spearman_ic": float(np.mean(ics)),
        "precision_at_k": float(np.mean(precision)),
        "excess_bps": float(np.mean(excess) * 10000),
        "ndcg_at_k": float(np.mean(ndcg)),
    }


def train(x, actual, count):
    from lightgbm import Dataset
    from lightgbm import train as boost

    group_size = x.shape[1]
    grades = np.stack([np.ceil(ranks(y) / group_size * 5) - 1 for y in actual]).astype(int)

    def fit(depth, rows):
        data = Dataset(
            x[rows].reshape(-1, x.shape[2]),
            label=grades[rows].ravel(),
            group=np.full(len(rows), group_size),
        )
        params = dict(
            max_depth=depth,
            num_leaves=2**depth,
            learning_rate=0.05,
            num_threads=1,
            seed=2704,
            objective="lambdarank",
            verbosity=-1,
            force_col_wise=True,
            deterministic=True,
        )
        return boost(params, data, num_boost_round=40)

    candidates = []
    for depth in (2, 4):
        obj = fit(depth, np.arange(FIT.start, FIT.stop))
        tune = predict(obj, x[TUNE])
        candidates.append((quality(tune, actual[TUNE], count)["spearman_ic"], depth))
    _, depth = max(candidates, key=lambda choice: (choice[0], -choice[1]))
    rows = np.r_[np.arange(FIT.start, FIT.stop), np.arange(TUNE.start, TUNE.stop)]
    return fit(depth, rows), depth


def predict(model, features_):
    days, names, cols = features_.shape
    return model.predict(features_.reshape(-1, cols), num_threads=1).reshape(days, names)


def replay(dates, opened, closes, scores, count, cap, bps, benchmark="ranked"):
    """Use the existing cash/inventory book, with five-session daily lots."""
    book = Account(bps)
    decisions = {i + 1: scores[i - SCORE.start] for i in range(SCORE.start, SCORE.stop, HOLD)}
    concentration = []
    for i in range(SCORE.start + 1, LAST + 1):
        open_prices = dict(zip(SYMBOLS, opened[i], strict=True))
        close_prices = dict(zip(SYMBOLS, closes[i], strict=True))
        book.exit_due(dates[i], i, open_prices, True)
        picks = []
        if benchmark == "market" and i == SCORE.start + 1:
            picks = [SYMBOLS[-1]]
        elif i in decisions and benchmark != "market":
            order = np.argsort(-decisions[i], kind="stable")
            picks = (
                list(SYMBOLS[:-1]) if benchmark == "equal" else [SYMBOLS[j] for j in order[:count]]
            )
        if picks:
            budget = book.cash * min(1 / len(picks), 1 if benchmark == "market" else cap / 100)
            due = LAST if benchmark == "market" else i + HOLD
            for name in picks:
                book.enter(dates[i], name, i, due, open_prices[name], budget, benchmark)
        book.mark(dates[i], i, close_prices)
        concentration.append(
            max((p.quantity * close_prices[name] for name, p in book.open.items()), default=0.0)
            / book.marks[-1]["equity"]
        )
    result = book.metrics()
    if book.open:
        raise ValueError("Daily experiment failed to liquidate")
    result["max_weight_pct"] = 100 * max(concentration)
    return book, result


def execute(config, progress):
    progress(8, "Generating the synthetic daily panel")
    start = perf_counter()
    dates, opened, closes, volumes = fixture()
    checksum = hashlib.sha256(
        "".join(dates).encode()
        + b"".join(data.astype("<f8").tobytes() for data in (opened, closes, volumes))
    ).hexdigest()
    data_ms = (perf_counter() - start) * 1000
    progress(28, "Building causal features and purged partitions")
    x, actual = features(closes, volumes), targets(opened)
    momentum = x[SCORE, :, 2]
    n, cap, cost = config.selection_count, config.concentration_pct, config.cost_bps
    progress(48, "Fitting the selected ranker")
    start = perf_counter()
    model, depth = train(x, actual, n) if config.ranker == "lambdarank" else (None, None)
    training_ms = (perf_counter() - start) * 1000
    progress(62, "Scoring held-out cross sections")
    start = perf_counter()
    score = predict(model, x[SCORE]) if model is not None else momentum
    inference_ms = (perf_counter() - start) * 1000
    result, control = quality(score, actual[SCORE], n), quality(momentum, actual[SCORE], n)
    progress(76, "Replaying portfolio and transaction-cost cases")
    start = perf_counter()
    book, portfolio = replay(dates, opened, closes, score, n, cap, cost)
    market_book, market = replay(dates, opened, closes, score, n, cap, cost, "market")
    _, equal = replay(dates, opened, closes, score, n, cap, cost, "equal")
    _, momentum_book = replay(dates, opened, closes, momentum, n, cap, cost)
    sensitivity = [
        {
            "bps": b,
            "return_pct": replay(dates, opened, closes, score, n, cap, b)[1]["net_return_pct"],
        }
        for b in sorted({0, 5, 10, 25, 50, cost})
    ]
    equity = []
    peak = book.capital
    for mark, trade_control in zip(book.marks, market_book.marks, strict=True):
        peak = max(peak, mark["equity"])
        equity.append(
            {
                **mark,
                "slot": 0,
                "benchmark": trade_control["equity"],
                "drawdown_pct": 100 * (1 - mark["equity"] / peak),
            }
        )
    pick = np.argsort(-score[0], kind="stable")
    return {
        "evidence": "synthetic",
        "dataset_sha256": checksum,
        "seed": SEED,
        "origins_sha256": hashlib.sha256("|".join(dates[SCORE]).encode()).hexdigest(),
        "source_sha256": hashlib.sha256(
            b"".join(
                Path(__file__).with_name(name).read_bytes()
                for name in ("ranking.py", "portfolio.py", "contracts.py")
            )
        ).hexdigest(),
        "model_revision": "daily-ranking-v1",
        "fit_origins": (len(SYMBOLS) - 1) * (FIT.stop - FIT.start + TUNE.stop - TUNE.start)
        if model is not None
        else 0,
        "scored_origins": int(score.size),
        "candidate_origins": int(score.size),
        "rows": int(opened.size),
        "dataset_ms": data_ms,
        "training_ms": training_ms,
        "inference_ms": inference_ms,
        "portfolio_ms": (perf_counter() - start) * 1000,
        "metrics": result,
        "baseline": control,
        "baseline_id": "momentum20",
        "depth": depth,
        "portfolio": portfolio,
        "benchmark": market,
        "equal_weight": equal,
        "strategy_control": {
            "strategy": "20-session momentum",
            "return_pct": momentum_book["net_return_pct"],
        },
        "equity": equity,
        "ledger": book.ledger,
        "cost_sensitivity": sensitivity,
        "ranking_snapshot": {
            "date": dates[SCORE.start],
            "rows": [
                {
                    "symbol": SYMBOLS[i],
                    "rank": j + 1,
                    "score": float(score[0, i]),
                    "selected": j < n,
                }
                for j, i in enumerate(pick)
            ],
        },
        "partitions": {
            label: [dates[part.start], dates[part.stop - 1]]
            for label, part in (("fit", FIT), ("tune", TUNE), ("evaluation", SCORE))
        },
    }
