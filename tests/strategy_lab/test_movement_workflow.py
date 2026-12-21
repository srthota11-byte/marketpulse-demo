from market_anomaly.strategy_lab.expanded_archive import expanded_study
from market_anomaly.strategy_lab.movement_archive import movement_study
from market_anomaly.strategy_lab.movement_workflow import observed_rows


class PriceFence:
    def __init__(self):
        self.calls = []

    def execute(self, query, params):
        self.calls.append((query, params))
        return iter(())


def test_sql_price_fence_refuses_all_dates_after_validation():
    import pytest

    dates = movement_study()
    store = PriceFence()
    with pytest.raises(ValueError, match="read fence"):
        observed_rows(store, dates.holdout[0])
    with pytest.raises(ValueError, match="read fence"):
        observed_rows(store, expanded_study().holdout[0])
    assert store.calls == []
    assert list(observed_rows(store, dates.validation[-1])) == []
    assert store.calls[0][1] == (str(dates.warmup[0]), str(dates.validation[-1]))


def test_complete_phase19_calendar_is_disjoint_and_sized():
    p = movement_study()
    assert [len(p.warmup), len(p.development), len(p.validation), len(p.holdout)] == [
        12,
        30,
        30,
        20,
    ]
    assert p.development[-1] < p.validation[0] < p.holdout[0]
    assert p.holdout[-1] < expanded_study().warmup[0]
