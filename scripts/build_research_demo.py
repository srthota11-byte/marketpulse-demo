"""Generate one deterministic, fictional Strategy Lab export without a data source."""

import argparse
from pathlib import Path

from market_anomaly.local_files import write_private_new
from market_anomaly.strategy_lab.__main__ import encoded
from market_anomaly.strategy_lab.demo import demo_sessions
from market_anomaly.strategy_lab.evaluate import evaluate
from market_anomaly.strategy_lab.protocol import PARTITIONS


def report():
    inputs = tuple(demo_sessions())
    roles = {item.session: PARTITIONS[index // 2] for index, item in enumerate(inputs)}
    result = evaluate(inputs, roles, evidence="synthetic", unlock_holdout=True)
    movement = {
        "cohort": "Fictional research example",
        "detail": (
            "Deterministic fictional outcomes illustrate how alert budgets and movement timing "
            "are reviewed. All rates in this view are demonstration values."
        ),
        "independent_status": "Synthetic demonstration",
        "budgets": [],
        "comparisons": [
            {
                "label": "Matched simple momentum",
                "value": "Illustrative",
                "detail": "Compare the same observation times and alert counts.",
            },
            {
                "label": "Evaluation partitions",
                "value": "Fictional",
                "detail": "The example has no market observations or independent trading evidence.",
            },
        ],
        "horizons": [
            {
                "label": "0.5% movement",
                "value": "15 min",
                "detail": "Primary absolute movement threshold in this example.",
            },
            {
                "label": "1.0% movement",
                "value": "15 min",
                "detail": "A stricter example outcome on the same eligible windows.",
            },
            {
                "label": "2.0% movement",
                "value": "15 min",
                "detail": "A rare outcome. Small counts limit interpretation.",
            },
        ],
        "lead": [
            {
                "label": "Strictly early",
                "value": "1 example",
                "detail": "The forecast preceded the entire modeled onset interval.",
            },
            {
                "label": "Time to crossing",
                "value": "14 min 29 s",
                "detail": "A completed threshold crossing can occur after movement has begun.",
            },
        ],
        "lead_distribution": [
            {"label": "Ambiguous", "count": 7},
            {"label": "Contemporaneous", "count": 5},
            {"label": "Strictly early", "count": 1},
            {"label": "Late", "count": 2},
        ],
        "calibration": [
            {"label": "Lower rank", "count": 200, "estimated": 0.06, "observed": 0.075},
            {"label": "Middle rank", "count": 100, "estimated": 0.10, "observed": 0.11},
            {"label": "Higher rank", "count": 50, "estimated": 0.19, "observed": 0.22},
            {"label": "Sparse range", "count": 3, "estimated": None, "observed": None},
        ],
        "calibration_detail": (
            "Fictional empirical frequencies illustrate sample size and calibration. "
            "They carry no live probability estimate."
        ),
    }
    for policy, hits in (
        ("Volume and relative strength", (4, 10, 15, 23, 39)),
        ("Simple momentum", (3, 7, 14, 24, 42)),
    ):
        for budget, count in zip((1, 3, 5, 10, 20), hits, strict=True):
            issued = 20 * budget
            movement["budgets"].append(
                {
                    "budget": budget,
                    "policy": policy,
                    "precision": count / issued,
                    "recall": count / 230,
                    "false_per_session": (issued - count) / 20,
                    "lead_seconds": 600 + 10 * budget,
                }
            )
    result["movement_intelligence"] = movement
    result["qualification"] = {
        "cohort": "Fictional research example",
        "detail": "Synthetic scenarios illustrate readiness and limitations.",
        "states": [
            {"label": "Ordinary anomaly", "detail": "A descriptive detector event."},
            {
                "label": "Elevated movement risk",
                "detail": "A research observation without directional qualification.",
            },
            {
                "label": "Insufficient evidence",
                "detail": "Further independent evidence would be required.",
            },
        ],
        "movement": movement["comparisons"],
        "decisions": [
            {
                "label": "Example candidate",
                "value": "Did not qualify",
                "detail": "False alerts and uncertain timing outweigh the point estimate.",
            }
        ],
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    write_private_new(args.out, encoded(report()))
    print(args.out)


if __name__ == "__main__":
    main()
