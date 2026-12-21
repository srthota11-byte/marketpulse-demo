"""Direction-neutral movement research with causal, cohort-wide alert capacity."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from math import sqrt
from statistics import median

from .expanded_signals import _opportunities, _paired_excess_interval, _valid_sessions
from .movement_archive import movement_study
from .predictive import OBSERVATION_CLOCK

VERSION = "phase19-movement-v1"
BUDGETS = (1, 3, 5, 10, 20)
PRIMARY_BUDGET = 5
HORIZON = 15
THRESHOLDS = (0.005, 0.01, 0.02)
DEDUPE = timedelta(minutes=30)
NOTIFICATION = timedelta(minutes=2)
RANDOM_SEED = "phase19-matched-research-v1"
PRIMARY = "volume-strength"
CONTROLS = {
    "eligible-grid": "Ordinary eligible observations",
    "time-random": "Time-matched random",
    "liquidity-random": "Time- and liquidity-matched random",
    "volume": "Relative volume alone",
    "momentum": "Simple recent-return momentum",
    "strength": "Relative strength alone",
    "volatility": "Volatility persistence",
    "anomaly": "Existing anomaly scores",
}
LABELS = {PRIMARY: "Persistent volume and relative strength", **CONTROLS}
# All budget-by-control comparisons, including the primary, share a family.
FAMILY_SIZE = len(BUDGETS) * len(CONTROLS)
CALIBRATION_EDGES = (0.2, 0.5, 1.0, 1.5)
CALIBRATION_MIN = 30


@dataclass(frozen=True)
class PriceOutcome:
    signed_return: float
    crossed: datetime | None
    onset_start: datetime | None
    onset_end: datetime | None
    observed_directional_move: float
    timing: str

    @property
    def event(self):
        return self.crossed is not None


def protocol():
    return {
        "version": VERSION,
        "universe": "Phase 18 fixed convenience cohort; no dated cap or sector imputation",
        "eligible_grid": (
            "Phase 18 causal equity liquidity and early-move gate, every third five-minute bar; "
            "retain only scheduled 15-minute horizons within the same session"
        ),
        "observation_clock": "modeled bar end +31 seconds (never actual recorded receipt)",
        "target": "absolute terminal return from first full eligible opening bar",
        "horizon_minutes": HORIZON,
        "movement_thresholds": THRESHOLDS,
        "primary_threshold": THRESHOLDS[0],
        "budgets": BUDGETS,
        "primary_budget": PRIMARY_BUDGET,
        "budget_rationale": "Five per session is within the requested three-to-ten product range.",
        "ranking": (
            "Use only simultaneous known observations. Core requires 2 persistent volume slots "
            "and absolute SPY-relative 15-minute move at least 20 bps. Rank by absolute "
            "SPY-relative return divided by 0.5% times persistent-slot count divided by 3; "
            "threshold is the unlabeled development median among eligible core rows."
        ),
        "pacing": (
            "One forecast per decision timestamp. Each budget releases equal capacity fractions "
            "on the announced completed-bar calendar; unused capacity carries forward."
        ),
        "dedupe": (
            "Do not emit the same symbol again within 30 minutes of an emitted forecast; "
            "15-minute outcomes remain separate eligible-grid opportunities."
        ),
        "matching": (
            "Baseline observations are drawn only at emitted primary timestamps and limited "
            "to that count, with identical debounce. Peer baselines exclude the source symbol; "
            "the liquidity peer matches the Phase 18 prior-venue dollar-volume band. "
            "Precisions are also computed on exact pairs with both outcomes observed."
        ),
        "controls": CONTROLS,
        "secondary_target_policy": "same forecast records and horizons, thresholds 1% and 2%",
        "onset": (
            "Open-to-close terminal outcome is independent of onboarding. Estimate onset "
            "as the first possible bar with a directional excursion "
            "at least one-quarter of threshold, using a separate pre-decision close. "
            "Determine whether the forecast preceded the entire onset bar. Exact intrabar "
            "onset and original provider publication were unavailable."
        ),
        "notification_stress_seconds": int(NOTIFICATION.total_seconds()),
        "calibration": {
            "score_edges": CALIBRATION_EDGES,
            "min_development_per_bin": CALIBRATION_MIN,
            "method": (
                "Unfitted descriptive development frequencies in fixed bins of core score, "
                "over the same eligible grid. Validation Brier/ECE only for supported bins."
            ),
        },
        "max_session": str(movement_study().validation[-1]),
        "advancement": {
            "minimum_sessions": 30,
            "minimum_paired_active_sessions": 20,
            "minimum_labeled_predictions": 100,
            "minimum_events": 20,
            "minimum_precision": 0.20,
            "maximum_false_alerts_per_session": 4,
            "minimum_remaining_median_crossing_seconds": 300,
            "minimum_strictly_early_share_after_delay": 0.50,
            "minimum_paired_precision_advantage_over_momentum": 0.03,
            "minimum_adjusted_interval_lower_bound": 0,
            "correction": f"familywise alpha .05 over {FAMILY_SIZE} budget/control comparisons",
        },
    }


def _score(row):
    magnitude = row.features["absolute_relative_return_15"]
    persistence = row.features["persistent_volume_slots"]
    return (
        (abs(magnitude) / 0.005) * (persistence / 3)
        if (magnitude is not None and persistence is not None)
        else None
    )


def _core_gate(row):
    f = row.features
    return (
        f["persistent_volume_slots"] is not None
        and f["persistent_volume_slots"] >= 2
        and f["absolute_relative_return_15"] is not None
        and f["absolute_relative_return_15"] >= 0.002
    )


def _ratio(a, b):
    return a / b if b else None


def _seed(day, row, name, source=""):
    return sha256(f"{RANDOM_SEED}:{day}:{row.at}:{name}:{source}:{row.symbol}".encode()).digest()


def _control_value(name, row):
    f = row.features
    if name == "volume":
        return f["relative_volume"]
    if name == "momentum":
        return abs(f["return_15"])
    if name == "strength":
        return f["absolute_relative_return_15"]
    if name == "volatility":
        return f["range_expansion"]
    if name == "anomaly":
        return f["anomaly_score"]
    raise ValueError(f"Unknown comparator {name}")


def _released(index, slots, budget):
    """Release the first unit at open and the remaining units over the calendar."""
    return 1 + (index * (budget - 1)) // max(1, slots - 1)


def _rank(day, groups, dates, budget, threshold):
    """Return source and peer decisions from the causal time stream."""
    histories = defaultdict(dict)
    selections = defaultdict(list)
    pairs = defaultdict(list)
    for index, at in enumerate(dates):
        if len(selections[PRIMARY]) >= _released(index, len(dates), budget):
            continue
        rows = groups.get(at, ())
        eligible = [
            row
            for row in rows
            if _core_gate(row)
            and _score(row) >= threshold
            and (
                row.symbol not in histories[PRIMARY]
                or at - histories[PRIMARY][row.symbol] >= DEDUPE
            )
        ]
        if not eligible:
            continue
        chosen = min(eligible, key=lambda row: (-_score(row), _seed(day, row, PRIMARY)))
        histories[PRIMARY][chosen.symbol] = at
        selections[PRIMARY].append(chosen)
        for name in CONTROLS:
            alternatives = [
                row
                for row in rows
                if (row.symbol not in histories[name] or at - histories[name][row.symbol] >= DEDUPE)
            ]
            if name == "liquidity-random":
                alternatives = [
                    row
                    for row in alternatives
                    if row.symbol != chosen.symbol and row.liquidity_band == chosen.liquidity_band
                ]
            elif name == "time-random":
                alternatives = [row for row in alternatives if row.symbol != chosen.symbol]
            if name == "eligible-grid":
                # Time-and-symbol opportunity scan without predictive information: rotate by hash.
                peer = min(alternatives, key=lambda r: _seed(day, r, name), default=None)
            elif name.endswith("random"):
                peer = min(
                    alternatives, key=lambda r: _seed(day, r, name, chosen.symbol), default=None
                )
            else:
                usable = [
                    (value, row)
                    for row in alternatives
                    if (value := _control_value(name, row)) is not None
                ]
                pair = min(usable, key=lambda x: (-x[0], _seed(day, x[1], name)), default=None)
                peer = pair[1] if pair is not None else None
            if peer is not None:
                selections[name].append(peer)
                pairs[name].append((chosen, peer))
                histories[name][peer.symbol] = at
    return selections, pairs


def _future(day, row, threshold):
    """Price the exact next-full-bar horizon without interpolation or a known-day rank."""
    entry = day.entry_index(row.at)
    count = HORIZON // 5
    if entry is None or entry + count > len(day.slots):
        return None
    trade = day.series(row.symbol, entry, entry + count - 1)
    if not trade or any(bar.volume <= 0 for bar in trade):
        return None
    gross = trade[-1].close / trade[0].open - 1
    if abs(gross) < threshold:
        return PriceOutcome(gross, None, None, None, abs(row.features["return_15"]), "no event")
    sign = 1 if gross > 0 else -1
    crossing = next(bar for bar in trade if sign * (bar.close / trade[0].open - 1) >= threshold)
    anchor = row.features["slot_position"]
    previous = day.series(row.symbol, anchor - 3, anchor, row.at)
    values = day.series(row.symbol, anchor + 1, entry + count - 1)
    observed = sign * row.features["return_15"]
    if not previous or not values:
        return PriceOutcome(gross, crossing.end, None, None, observed, "ambiguous")
    line = previous[0].close
    all_bars = [*previous[1:], *values]
    if any(bar.volume <= 0 for bar in all_bars):
        return PriceOutcome(gross, crossing.end, None, None, observed, "ambiguous")

    def reached(bar):
        extreme = bar.high if sign > 0 else bar.low
        return sign * (extreme / line - 1)

    def close_advance(bar):
        return sign * (bar.close / line - 1)

    earlier_crossing = any(close_advance(bar) >= threshold for bar in previous[1:])
    crossing_index = all_bars.index(crossing)
    # Keep earlier excursions that any five-minute range could have recorded. Taking the
    # earliest candidate makes the strict post-decision timing test conservative.
    onset = next(
        (bar for bar in all_bars[: crossing_index + 1] if reached(bar) >= threshold / 4), None
    )
    if onset is None:
        return PriceOutcome(gross, crossing.end, None, None, observed, "ambiguous")
    if earlier_crossing:
        timing = "late"
    elif onset.known_at <= row.at and close_advance(onset) >= threshold / 4:
        timing = "contemporaneous"
    elif onset.start >= row.at:
        timing = "strictly early"
    else:
        timing = "ambiguous"
    return PriceOutcome(gross, crossing.end, onset.start, onset.end, observed, timing)


def _quantiles(values):
    values = sorted(values)
    if not values:
        return {"count": 0, "p10": None, "median": None, "p90": None}
    last = len(values) - 1
    return {
        "count": len(values),
        "p10": values[round(last * 0.1)],
        "median": median(values),
        "p90": values[round(last * 0.9)],
    }


def _key(row):
    return row.symbol, row.at


def _stats(selected, base_count, base_events, days):
    labeled = [(row, outcome) for row, outcome in selected if outcome is not None]
    hits = [(row, outcome) for row, outcome in labeled if outcome.event]
    numbers = Counter(outcome.timing for _, outcome in hits)
    lead = [(outcome.crossed - row.at).total_seconds() for row, outcome in hits]
    strict = [
        (row, outcome)
        for row, outcome in hits
        if outcome.timing == "strictly early" and outcome.onset_start >= row.at + NOTIFICATION
    ]
    symbols = Counter(row.symbol for row, _ in selected)
    false = len(labeled) - len(hits)
    precision = _ratio(len(hits), len(labeled))
    base = _ratio(base_events, base_count)
    return {
        "predictions": len(selected),
        "labeled_predictions": len(labeled),
        "events": len(hits),
        "missed_events": base_events - len(hits),
        "precision": precision,
        "recall": _ratio(len(hits), base_events),
        "base_rate": base,
        "lift": _ratio(precision, base) if precision is not None else None,
        "false_alerts": false,
        "false_alerts_per_session": false / days,
        "lead_seconds": _quantiles(lead),
        "median_lead_seconds": median(lead) if lead else None,
        "remaining_lead_seconds": _quantiles(
            [max(0, n - NOTIFICATION.total_seconds()) for n in lead]
        ),
        "timing": {
            name: numbers[name]
            for name in ("strictly early", "contemporaneous", "late", "ambiguous")
        },
        "early_movement_count": numbers["strictly early"],
        "strictly_early_after_delay": len(strict),
        "active_sessions": len({row.at.date() for row, _ in labeled}),
        "top_symbol": symbols.most_common(1)[0][0] if symbols else None,
        "top_symbol_share": _ratio(max(symbols.values(), default=0), len(selected)),
        "event_examples": [
            {
                "symbol": row.symbol,
                "decision_at": row.at.isoformat(),
                "onset_from": outcome.onset_start.isoformat() if outcome.onset_start else None,
                "onset_to": outcome.onset_end.isoformat() if outcome.onset_end else None,
                "crossed_at": outcome.crossed.isoformat(),
                "classification": outcome.timing,
                "causal_directional_pre_move": outcome.observed_directional_move,
            }
            for row, outcome in hits
        ],
    }


def _paired(records, dates):
    daily = {day: [0, 0, 0, 0] for day in dates}
    for left, _, target, control in records:
        if target is None or control is None:
            continue
        counts = daily[left.at.date()]
        counts[0] += target.event
        counts[1] += 1
        counts[2] += control.event
        counts[3] += 1
    a, n, b, _ = map(sum, zip(*daily.values(), strict=True))
    return {
        "count": n,
        "primary_precision": _ratio(a, n),
        "control_precision": _ratio(b, n),
        "difference": _ratio(a - b, n),
        "relative_lift": _ratio(a, b),
        "adjusted_interval": _paired_excess_interval(list(daily.values()), FAMILY_SIZE),
        "daily": [
            {"session": day.isoformat(), "primary_hits": k, "matches": count, "control_hits": c}
            for day, (k, count, c, _) in daily.items()
        ],
    }


def _bin(score):
    return sum(score >= edge for edge in CALIBRATION_EDGES)


def _wilson(hits, seen):
    if not seen:
        return None
    p = hits / seen
    z = 1.96
    width = 1 + z * z / seen
    middle = (p + z * z / (2 * seen)) / width
    offset = z * sqrt((p * (1 - p) + z * z / (4 * seen)) / seen) / width
    return {"lower": middle - offset, "upper": middle + offset}


def _calibration(dev, val):
    buckets = [[0, 0, 0, 0] for _ in range(len(CALIBRATION_EDGES) + 1)]
    for partition, split in enumerate((dev, val)):
        for row, outcome in split:
            score = _score(row)
            if score is None or outcome is None:
                continue
            target = buckets[_bin(score)]
            target[partition * 2] += outcome.event
            target[partition * 2 + 1] += 1
    bin_values = []
    supported = brier = expected_error = baseline_error = 0
    total_dev = sum(row[1] for row in buckets)
    fixed_base = _ratio(sum(row[0] for row in buckets), total_dev)
    for index, (dh, dn, vh, vn) in enumerate(buckets):
        forecast = dh / dn if dn >= CALIBRATION_MIN else None
        actual = _ratio(vh, vn)
        if forecast is not None and vn:
            supported += vn
            brier += vh * (1 - forecast) ** 2 + (vn - vh) * forecast**2
            expected_error += vn * abs(forecast - actual)
            baseline_error += vh * (1 - fixed_base) ** 2 + (vn - vh) * fixed_base**2
        bin_values.append(
            {
                "score_lower": CALIBRATION_EDGES[index - 1] if index else 0,
                "score_upper": CALIBRATION_EDGES[index] if index < len(CALIBRATION_EDGES) else None,
                "development_count": dn,
                "development_rate": forecast,
                "validation_count": vn,
                "validation_rate": actual,
                "validation_interval": _wilson(vh, vn),
            }
        )
    return {
        "status": "Descriptive retrospective calibration only",
        "bins": bin_values,
        "brier": _ratio(brier, supported),
        "baseline_brier": _ratio(baseline_error, supported),
        "ece": _ratio(expected_error, supported),
        "scored": supported,
        "labeled_validation": sum(row[3] for row in buckets),
        "interval_note": "Bin Wilson intervals are descriptive; windows can be dependent.",
        "score_kind": "Experimental volume-strength ranking, never anomaly probability.",
    }


def _candidate_days(days, history):
    for day in days:
        rows, _, _ = _opportunities(day, history, {})
        history.append(day)
        # Publishability depends on the known session close, not on future prints.
        yield (
            day,
            [
                row
                for row in rows
                if (entry := day.entry_index(row.at)) is not None
                and entry + HORIZON // 5 <= len(day.slots)
            ],
        )


def _evaluate_split(daily_candidates, threshold):
    base = {value: [] for value in THRESHOLDS}
    selections = defaultdict(list)
    pairs = defaultdict(list)
    dates = []
    for day, rows in daily_candidates:
        dates.append(day.session)
        grid = [
            day.slots[i].end + OBSERVATION_CLOCK
            for i in range(2, len(day.slots), 3)
            if i + 2 + HORIZON // 5 <= len(day.slots)
        ]
        groups = defaultdict(list)
        result = {}
        for row in rows:
            groups[row.at].append(row)
            result[_key(row)] = {value: _future(day, row, value) for value in THRESHOLDS}
            for value in THRESHOLDS:
                base[value].append((row, result[_key(row)][value]))
        for budget in BUDGETS:
            selected, matched = _rank(day.session, groups, grid, budget, threshold)
            for name, items in selected.items():
                selections[budget, name].extend((row, result[_key(row)]) for row in items)
            for name, related in matched.items():
                pairs[budget, name].extend(
                    (
                        left,
                        right,
                        result[_key(left)][THRESHOLDS[0]],
                        result[_key(right)][THRESHOLDS[0]],
                    )
                    for left, right in related
                )
    reports = []
    for budget in BUDGETS:
        for name, label in LABELS.items():
            selected = selections[budget, name]
            labeled = base[THRESHOLDS[0]]
            stats = _stats(
                [(row, outcomes[THRESHOLDS[0]]) for row, outcomes in selected],
                sum(o is not None for _, o in labeled),
                sum(o is not None and o.event for _, o in labeled),
                len(dates),
            )
            reports.append(
                {
                    "budget": budget,
                    "rule": name,
                    "label": label,
                    **stats,
                    "paired_primary": _paired(pairs[budget, name], dates)
                    if name != PRIMARY
                    else None,
                }
            )
    thresholds = []
    for value, items in base.items():
        available = sum(outcome is not None for _, outcome in items)
        hits = sum(outcome is not None and outcome.event for _, outcome in items)
        sample = [(row, outcomes[value]) for row, outcomes in selections[PRIMARY_BUDGET, PRIMARY]]
        thresholds.append({"threshold": value, **_stats(sample, available, hits, len(dates))})
    return reports, thresholds, base[THRESHOLDS[0]], selections


def _subgroups(items, selected, day_count):
    dimensions = {
        "security": lambda row: row.symbol,
        "liquidity": lambda row: row.liquidity_band,
        "market": lambda row: row.regime,
        "time_of_day": lambda row: row.time_band,
        "volatility": lambda row: (
            "Unknown"
            if row.features["range_expansion"] is None
            else "Elevated recent range"
            if row.features["range_expansion"] >= 1.5
            else "Ordinary recent range"
        ),
    }
    output = {}
    for name, group in dimensions.items():
        totals = defaultdict(lambda: [0, 0])
        forecasts = defaultdict(list)
        for row, outcome in items:
            if outcome is not None:
                totals[group(row)][0] += 1
                totals[group(row)][1] += outcome.event
        for row, outcomes in selected:
            outcome = outcomes[THRESHOLDS[0]]
            forecasts[group(row)].append((row, outcome))
        output[name] = [
            {
                "group": key,
                **{
                    k: value
                    for k, value in _stats(
                        forecasts[key],
                        available,
                        hits,
                        day_count,
                    ).items()
                    if k in {"labeled_predictions", "events", "precision", "base_rate", "lift"}
                },
            }
            for key, (available, hits) in sorted(totals.items())
        ]
    output["sector"] = "Unverified historical sector coverage"
    output["market_cap"] = "Unverified dated market capitalization"
    return output


def _qualify(rows, dates):
    gates = protocol()["advancement"]
    main = next(row for row in rows if row["budget"] == PRIMARY_BUDGET and row["rule"] == PRIMARY)
    tempo = next(
        row for row in rows if row["budget"] == PRIMARY_BUDGET and row["rule"] == "momentum"
    )
    paired = tempo["paired_primary"]
    interval = paired["adjusted_interval"]
    early = _ratio(main["strictly_early_after_delay"], main["events"])
    blockers = []
    if len(dates) < gates["minimum_sessions"] or main["active_sessions"] < 20:
        blockers.append("Insufficient independent sessions")
    if (
        main["labeled_predictions"] < gates["minimum_labeled_predictions"]
        or main["events"] < gates["minimum_events"]
    ):
        blockers.append("Insufficient labeled forecasts or events")
    if (main["precision"] or 0) < gates["minimum_precision"]:
        blockers.append("Precision below 20%")
    if main["false_alerts_per_session"] > gates["maximum_false_alerts_per_session"]:
        blockers.append("False-alert burden above four per session")
    if (main["remaining_lead_seconds"]["median"] or 0) < 300 or (early or 0) < 0.50:
        blockers.append("Insufficient strictly early warning after modeled delay")
    if (paired["difference"] or 0) < 0.03 or not interval or interval["lower"] <= 0:
        blockers.append("Insufficient matched momentum advantage after multiplicity correction")
    return {
        "status": "Eligible for separate review" if not blockers else "Did not qualify",
        "reasons": blockers,
        "primary_budget": PRIMARY_BUDGET,
        "primary_vs_momentum": paired,
        "strictly_early_delayed_share": early,
    }


def evaluate(development, validation, *, warmup=()):
    """Evaluate only the independently justified, earlier development and validation epoch."""
    warmup, development, validation = map(tuple, (warmup, development, validation))
    dates = [item.session for item in (*warmup, *development, *validation)]
    study = movement_study()
    role_dates = [set(study.warmup), set(study.development), set(study.validation)]
    inputs = (warmup, development, validation)
    if (
        not development
        or not validation
        or dates != sorted(set(dates))
        or any(
            item.session not in allowed
            for rows, allowed in zip(inputs, role_dates, strict=True)
            for item in rows
        )
    ):
        raise ValueError("Phase 19 requires the registered chronology and refuses sealed sessions")
    dev_days, earlier = _valid_sessions(development, warmup, "development")
    val_days, _ = _valid_sessions(validation, (), "validation")
    dev_opportunities = list(_candidate_days(dev_days, earlier))
    raw = [_score(row) for _, rows in dev_opportunities for row in rows if _core_gate(row)]
    threshold = median(raw) if raw else float("inf")
    dev_results, dev_thresholds, dev_base, _ = _evaluate_split(dev_opportunities, threshold)
    del dev_opportunities
    val_results, val_thresholds, val_base, chosen = _evaluate_split(
        _candidate_days(val_days, earlier), threshold
    )
    primary = chosen[PRIMARY_BUDGET, PRIMARY]
    qualification = _qualify(val_results, [day.session for day in val_days])
    return {
        "protocol": protocol(),
        "frozen_development_score_threshold": threshold if raw else None,
        "development": {
            "sessions": len(dev_days),
            "budgets": dev_results,
            "thresholds": dev_thresholds,
            "opportunities": len(dev_base),
        },
        "validation": {
            "sessions": len(val_days),
            "budgets": val_results,
            "thresholds": val_thresholds,
            "opportunities": len(val_base),
            "calibration": _calibration(dev_base, val_base),
            "subgroups": _subgroups(val_base, primary, len(val_days)),
            "eligibility": qualification,
        },
    }
