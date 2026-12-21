from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from market_anomaly.config import DetectorConfig
from market_anomaly.detector import detect
from market_anomaly.features import Features, compute_features
from market_anomaly.model import Bar, day_start, normalize, sessions
from market_anomaly.providers import SYNTHETIC


def sample() -> tuple[tuple[date, ...], list[Bar]]:
    dates = sessions(date(2025, 3, 6), date(2025, 3, 13))
    bars = [
        Bar(SYNTHETIC, "TEST", day, price, price, price, price, volume)
        for day, price, volume in zip(
            dates, [100, 110, 99, 118.8, 115, 120], [10, 20, 40, 120, 10, 10], strict=True
        )
    ]
    return dates, bars


def test_session_calendar_and_daylight_saving():
    assert sessions(date(2025, 7, 3), date(2025, 7, 7)) == (
        date(2025, 7, 3),
        date(2025, 7, 7),
    )
    assert day_start(date(2025, 3, 7)) == datetime(2025, 3, 7, 5, tzinfo=UTC)
    assert day_start(date(2025, 3, 10)) == datetime(2025, 3, 10, 4, tzinfo=UTC)


def test_normalization_orders_and_drops_identical_duplicates():
    dates, bars = sample()
    assert normalize([*reversed(bars), bars[0]], SYNTHETIC, "TEST", dates) == bars
    with pytest.raises(ValueError, match="Conflicting duplicate"):
        normalize([bars[0], replace(bars[0], volume=5)], SYNTHETIC, "TEST", dates)


@pytest.mark.parametrize(
    "changes",
    [
        {"volume": -1},
        {"close": 0},
        {"close": float("nan")},
        {"high": 1},
        {"low": 900},
        {"open": float("inf")},
        {"volume": True},
        {"symbol": "WRONG"},
        {"session": date(2025, 3, 8)},
    ],
)
def test_normalization_rejects_invalid_bars(changes):
    dates, bars = sample()
    with pytest.raises(ValueError):
        normalize([replace(bars[0], **changes)], SYNTHETIC, "TEST", dates)


def test_causal_feature_formulas():
    dates, bars = sample()
    config = DetectorConfig(lookback=2, momentum_sessions=2, min_dollar_volume=1)
    rows = compute_features(bars, dates, config)
    assert rows[0].return_1d is None
    assert rows[2].status == "warming up"
    assert detect(rows[2], config) is None
    row = rows[3]
    assert row.status == "ready"
    assert row.return_1d == pytest.approx(0.2)
    assert row.mean_volume == 30
    assert row.relative_volume == 4
    assert row.volatility == pytest.approx(0.1)
    assert row.return_z == pytest.approx(2)
    assert row.volume_z == 9
    assert row.dollar_volume == pytest.approx(14256)
    assert row.momentum == pytest.approx(0.08)


@pytest.mark.parametrize("gap", ["missing", "zero"])
def test_gap_resets_price_and_volume_history(gap):
    dates, bars = sample()
    config = DetectorConfig(lookback=2, momentum_sessions=2, min_dollar_volume=1)
    subset = [*bars[:3], *bars[4:]]
    if gap == "zero":
        subset.append(replace(bars[3], volume=0))
    rows = {row.bar.session: row for row in compute_features(subset, dates, config)}
    if gap == "zero":
        assert rows[dates[3]].status == "zero volume"
        assert rows[dates[3]].dollar_volume == 0
    else:
        assert dates[3] not in rows
    assert rows[dates[4]].return_1d is None
    assert rows[dates[5]].status == "warming up"


def test_constant_baselines_keep_unavailable_z_scores_out_of_ranking():
    dates, bars = sample()
    config = DetectorConfig(lookback=2, momentum_sessions=1, min_dollar_volume=1)
    constant = [replace(bar, open=100, high=100, low=100, close=100, volume=10) for bar in bars]
    constant[3] = replace(constant[3], volume=100)
    row = compute_features(constant, dates, config)[3]
    assert row.volatility == 0
    assert row.return_z is None and row.volume_z is None
    assert detect(row, config).triggers[0].feature == "relative_volume"


def test_scoring_combines_thresholded_components_without_double_counting_volume():
    _, bars = sample()
    config = DetectorConfig()
    features = Features(
        bars[0], "ready", 1e6, return_z=-6, volume_z=4.5, relative_volume=2, momentum=-0.07
    )
    alert = detect(features, config)
    assert alert.score == 81.25
    assert alert.severity == "high"
    assert [trigger.contribution for trigger in alert.triggers] == [45, 26.25, 10]
    assert "+4.50" in alert.explanation
    assert alert.detected_at == bars[0].available_at
    assert alert.age_at_detection_seconds == 86400
    assert detect(features, replace(config, alert_threshold=82)) is None
    assert detect(replace(features, status="below liquidity floor"), config) is None
