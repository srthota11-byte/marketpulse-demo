"""Synthetic causal experiment, supervised adapters, and Phase 26 portfolio replay."""

import hashlib
import math
from datetime import date, timedelta
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

import numpy as np

from .contracts import DATASETS, SYMBOLS, JobConfig
from .portfolio import simulate

REVISION = "synthetic-ohlcv-v1"
SPLITS = {"train": (20, 30), "development": (30, 34), "evaluation": (34, 40)}


def dataset(key):
    rng = np.random.Generator(np.random.PCG64(DATASETS[key]))
    raw = np.empty((40, 5, 78, 5), dtype="<f8")
    prior = np.array([69.0, 112.0, 95.0, 136.0, 105.0])
    for d in range(40):
        market = rng.normal(0, 0.0007 if d % 5 < 3 else 0.0016, 78)
        pulse = slice(29 + d % 6, 39 + d % 6)
        for s in range(5):
            returns = market + rng.normal(0, (0.0009 + s * 0.0002), 78)
            intensity = 1.7 if key == "synthetic-stress-v1" else 1.0
            returns[pulse] += intensity * (0.0013 if (d + s) % 4 < 2 else -0.0013)
            returns[53:58] -= intensity * np.mean(returns[pulse]) / 3
            close = prior[s] * np.exp(np.cumsum(returns))
            opened = np.r_[prior[s], close[:-1]]
            amplitude = rng.uniform(0.0001, 0.0015, 78)
            volume = rng.integers(12_000, 42_000, 78).astype(float)
            if (d + s) % 3 == 0:
                volume[pulse] *= 4
            raw[d, s] = np.stack(
                (
                    opened,
                    np.maximum(opened, close) * (1 + amplitude),
                    np.minimum(opened, close) * (1 - amplitude),
                    close,
                    volume,
                ),
                axis=1,
            )
            prior[s] = close[-1]
    values = np.round(raw, 7)
    sha = hashlib.sha256(values.tobytes()).hexdigest()
    return values, sha


def inputs(raw, config, section):
    start, stop = SPLITS[section]
    x, origins = [], []
    for d in range(start, stop):
        today = raw[d]
        history = raw[d - 20 : d, :, :, 4]
        typical = np.median(history, axis=0)
        logs = np.log1p(history)
        center = np.median(logs, axis=0)
        spread = np.maximum(np.median(abs(logs - center), axis=0) * 1.4826, 1e-9)
        last_flag = {s: -100 for s in config.symbols}
        for j in range(78):
            for s, symbol in enumerate(SYMBOLS[:-1]):
                if symbol not in last_flag:
                    continue
                volume = today[s, j, 4]
                ratio = volume / typical[s, j]
                z = (math.log1p(volume) - center[s, j]) / spread[s, j]
                anomaly = ratio >= 2 and z >= 3 and j - last_flag[symbol] >= 12
                if anomaly:
                    last_flag[symbol] = j
                if j < 24 or j % 3:
                    continue
                window = today[s, j + 1 - config.context : j + 1, 3]
                daily = today[s, j - 12 : j + 1, 3]
                recent = np.diff(np.log(window))
                broad = today[-1, j - 12 : j + 1, 3]
                momentum = math.log(daily[-1] / daily[0]) * 1e4
                short = math.log(daily[-1] / daily[-4]) * 1e4
                vol = float(recent.std() * 1e4)
                relative = momentum - math.log(broad[-1] / broad[0]) * 1e4
                features = [short, momentum, vol, relative, j / 77]
                if config.features == "price-volume":
                    features.extend((float(math.log(ratio)), float(z)))
                x.append(features)
                market_move = today[-1, j, 3] / today[-1, 0, 0] - 1
                origins.append(
                    (
                        d,
                        j,
                        symbol,
                        {
                            "momentum": momentum,
                            "short": short,
                            "volume_anomaly": bool(anomaly),
                            "regime": "up"
                            if market_move > 0.0025
                            else "down"
                            if market_move < -0.0025
                            else "flat",
                        },
                    )
                )
    return np.asarray(x), origins


def offset(config):
    # A one-second computation allowance puts the modeled decision after the origin.
    return 1 + (config.information_delay + config.execution_delay) // 5


def labeled(raw, config, x, origins):
    chosen, returns = [], []
    for i, (day, j, symbol, _) in enumerate(origins):
        start = j + offset(config)
        stop = start + config.horizon // 5
        if stop < 78:
            series = raw[day, SYMBOLS.index(symbol), :, 3]
            chosen.append(i)
            returns.append((series[stop] / series[start] - 1) * 1e4)
    observed = np.asarray(returns)
    target = observed
    if config.task == "movement":
        target = (abs(observed) >= 50).astype(float)
    elif config.task == "direction":
        target = (observed > 0).astype(float)
    return x[chosen], target, chosen


def fit(model, x, y, config):
    if model == "frequency":
        mean = float(y.mean())
        return lambda a: np.full(len(a), mean)
    if model == "zero":
        return lambda a: np.zeros(len(a))
    if model == "volatility":
        scale = math.sqrt(config.horizon / 5) * math.sqrt(2)
        return lambda a: np.array([math.erfc(50 / max(v * scale, 1e-9)) for v in a[:, 2]])
    mean = x.mean(0)
    std = np.maximum(x.std(0), 1e-9)

    def transform(a):
        return np.c_[np.ones(len(a)), (a - mean) / std]

    design = transform(x)
    penalty = np.r_[0.0, np.ones(design.shape[1] - 1)]
    if model == "ridge":
        coefficients = np.linalg.solve(design.T @ design + np.diag(penalty), design.T @ y)
        return lambda a: transform(a) @ coefficients

    def probability(a):
        return 1 / (1 + np.exp(-np.clip(a, -35.0, 35.0)))

    coefficients = np.zeros(design.shape[1])
    for _ in range(240):
        gradient = design.T @ (probability(design @ coefficients) - y) / len(y)
        coefficients -= 0.16 * (gradient + 0.025 * penalty * coefficients)
    return lambda a: probability(transform(a) @ coefficients)


def discrimination(y, scores):
    positive = scores[y == 1]
    negative = scores[y == 0]
    if not len(positive) or not len(negative):
        return None, None
    difference = positive[:, None] - negative
    auc = float(((difference > 0) + 0.5 * (difference == 0)).mean())
    order = np.argsort(-scores)
    cut = np.r_[scores[order][1:] != scores[order][:-1], True]
    count = np.arange(1, len(order) + 1)[cut]
    tp = np.cumsum(y[order])[cut]
    ap = float((np.diff(np.r_[0, tp]) * tp / count).sum() / len(positive))
    return auc, ap


def metrics(task, y, pred):
    if task == "return":
        return {
            "mae_bps": float(abs(y - pred).mean()),
            "rmse_bps": float(np.sqrt(((y - pred) ** 2).mean())),
        }
    auc, ap = discrimination(y, pred)
    p = np.clip(pred, 1e-6, 1 - 1e-6)
    buckets = np.minimum((pred * 10).astype(int), 9)
    calibration = [
        {
            "score": float(pred[buckets == i].mean()),
            "observed": float(y[buckets == i].mean()),
            "count": int((buckets == i).sum()),
        }
        for i in range(10)
        if np.any(buckets == i)
    ]
    return {
        "roc_auc": auc,
        "average_precision": ap,
        "brier": float(((y - pred) ** 2).mean()),
        "log_loss": float((-y * np.log(p) - (1 - y) * np.log1p(-p)).mean()),
        "positive_rate": float(y.mean()),
        "calibration": calibration,
    }


def portfolio_results(raw, config, origins, predictions, progress):
    dates = [(date(2025, 1, 6) + timedelta(days=d)).isoformat() for d in range(40)]
    syms = (*config.symbols, SYMBOLS[-1])
    selected = [SYMBOLS.index(symbol) for symbol in syms]
    start, stop = SPLITS[config.partition]
    batch = {dates[d]: raw[d, selected] for d in range(start, stop)}
    panels = {day: {} for day in batch}
    for (d, j, symbol, row), prob in zip(origins, predictions, strict=True):
        panels[dates[d]][j, symbol] = {**row, "scores": {"price-logistic": float(prob)}}

    def replay(policy, delay, cost, *, benchmark=False):
        return simulate(
            batch,
            panels,
            syms,
            policy,
            delay,
            config.horizon // 5,
            cost,
            capital=config.capital,
            position_size=config.position_size,
            max_positions=config.max_positions,
            constrain_passive=not benchmark,
        )

    start_clock = perf_counter()
    primary = replay(config.strategy, offset(config), config.cost_bps)
    benchmark = replay("S1", offset(config), config.cost_bps, benchmark=True)
    progress(82, "Running cost and delay sensitivities")
    costs = [
        {
            "bps": b,
            "return_pct": replay(config.strategy, offset(config), b).metrics()["net_return_pct"],
        }
        for b in (5, 10, 25, 50)
    ]
    delay = [
        {
            "extra_minutes": d,
            "return_pct": replay(
                config.strategy, offset(config) + d // 5, config.cost_bps
            ).metrics()["net_return_pct"],
        }
        for d in (0, 5, 15)
    ]
    control_id = {"S4": "S3", "S6": "S5", "S7": "S3", "S8": "S3", "S10": "S9"}.get(
        config.strategy, "S0"
    )
    control = replay(control_id, offset(config), config.cost_bps).metrics()
    metrics_primary = primary.metrics()
    baseline = benchmark.metrics()
    prior = config.capital
    daily = []
    for row in primary.marks:
        if row["slot"] == 77:
            daily.append({"day": row["day"], "return_pct": 100 * (row["equity"] / prior - 1)})
            prior = row["equity"]
    peak = config.capital
    marks = []
    for row, bench in zip(primary.marks, benchmark.marks, strict=True):
        peak = max(peak, row["equity"])
        marks.append(
            {
                **row,
                "benchmark": bench["equity"],
                "drawdown_pct": 100 * (1 - row["equity"] / peak),
                "cumulative_pct": 100 * (row["equity"] / config.capital - 1),
            }
        )
    return {
        "portfolio": metrics_primary,
        "benchmark": baseline,
        "strategy_control": {"strategy": control_id, "return_pct": control["net_return_pct"]},
        "equity": marks,
        "ledger": primary.ledger,
        "daily": daily,
        "cost_sensitivity": costs,
        "delay_sensitivity": delay,
        "simulation_ms": (perf_counter() - start_clock) * 1000,
        "execution": "Whole-share bar-close proxies and modeled costs",
    }


def execute(config: JobConfig, progress=lambda *_: None):
    if config.kind == "ranking":
        from .ranking import execute as execute_ranking

        return execute_ranking(config, progress)
    progress(8, "Generating synthetic observations")
    began = perf_counter()
    raw, checksum = dataset(config.dataset)
    data_ms = (perf_counter() - began) * 1000
    progress(25, "Building causal features and chronological partitions")
    x_train, origins_train = inputs(raw, config, "train")
    x_train, y_train, _ = labeled(raw, config, x_train, origins_train)
    x, origins = inputs(raw, config, config.partition)
    x_eval, y, chosen = labeled(raw, config, x, origins)
    progress(52, "Fitting the selected local adapter")
    started = perf_counter()
    model = fit(config.model, x_train, y_train, config)
    train_ms = (perf_counter() - started) * 1000
    progress(68, "Scoring the evaluation partition")
    started = perf_counter()
    forecast = model(x)
    inference_ms = (perf_counter() - started) * 1000
    model_metrics = metrics(config.task, y, forecast[chosen])
    baseline_name = "zero" if config.task == "return" else "frequency"
    base = fit(baseline_name, x_train, y_train, config)(x_eval)
    identity = hashlib.sha256(repr([(origins[i][:3]) for i in chosen]).encode()).hexdigest()
    result = {
        "evidence": "synthetic",
        "dataset_sha256": checksum,
        "dataset_revision": REVISION,
        "seed": DATASETS[config.dataset],
        "origins_sha256": identity,
        "sessions": SPLITS,
        "versions": {"numpy": version("numpy"), "market-anomaly": version("market-anomaly")},
        "model_revision": "cpu-reference-v1",
        "source_sha256": hashlib.sha256(
            b"".join(
                Path(__file__).with_name(name).read_bytes()
                for name in ("engine.py", "portfolio.py", "contracts.py")
            )
        ).hexdigest(),
        "rows": int(raw.shape[0] * raw.shape[1] * raw.shape[2]),
        "fit_origins": len(y_train),
        "scored_origins": len(y),
        "candidate_origins": len(origins),
        "training_ms": train_ms,
        "inference_ms": inference_ms,
        "dataset_ms": data_ms,
        "metrics": model_metrics,
        "baseline": metrics(config.task, y, base),
        "baseline_id": baseline_name,
    }
    if config.kind == "portfolio":
        result.update(portfolio_results(raw, config, origins, forecast, progress))
    return result
