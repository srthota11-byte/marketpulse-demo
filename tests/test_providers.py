from datetime import date
from urllib.error import HTTPError

import pytest

from market_anomaly.model import day_start
from market_anomaly.providers import MassiveProvider, ProviderError

START, END = date(2025, 3, 6), date(2025, 3, 10)
BASE = "https://api.massive.com/v2/aggs/ticker/AAPL/range/1/day/"


def page(day, **fields):
    return {
        "ticker": "AAPL",
        "adjusted": False,
        "status": "OK",
        "results": [
            {
                "t": int(day_start(day).timestamp() * 1000),
                "o": 100,
                "h": 103,
                "l": 99,
                "c": 102,
                "v": 1010.25,
            }
        ],
        **fields,
    }


def test_massive_days_parse_and_follow_numeric_page_cursor(monkeypatch):
    adapter = MassiveProvider("local-placeholder")
    next_url = f"{BASE}1741323600000/{END}?cursor=token"
    responses = iter([page(START, next_url=next_url), page(END)])
    requested = []

    def request(url):
        requested.append(url)
        return next(responses)

    monkeypatch.setattr(adapter, "_page", request)
    bars = adapter.fetch("AAPL", START, END)
    assert requested == [f"{BASE}{START}/{END}?adjusted=false&sort=asc&limit=50000", next_url]
    assert [bar.session for bar in bars] == [START, END]
    assert bars[0].volume == 1010.25
    assert bars[0].observation_at.hour == 5 and bars[1].observation_at.hour == 4
    assert bars[0].source.data_kind == "historical"


def test_massive_rejects_cross_origin_pagination(monkeypatch):
    adapter = MassiveProvider("local-placeholder")
    monkeypatch.setattr(
        adapter, "_page", lambda url: page(START, next_url="https://example.org/?cursor=token")
    )
    with pytest.raises(ProviderError, match="pagination URL"):
        adapter.fetch("AAPL", START, END)


@pytest.mark.parametrize(
    "payload",
    [
        {"ticker": "WRONG"},
        {"adjusted": True},
        {"results": [{"t": 0}]},
        {"results": "bad"},
    ],
)
def test_massive_rejects_malformed_responses(monkeypatch, payload):
    adapter = MassiveProvider("local-placeholder")
    monkeypatch.setattr(adapter, "_page", lambda url: page(START, **payload))
    with pytest.raises(ProviderError, match="malformed"):
        adapter.fetch("AAPL", START, END)


def test_massive_rate_limit_error_omits_response_body_and_key(monkeypatch):
    adapter = MassiveProvider("local-placeholder")

    def rate_limited(req, timeout):
        assert req.get_header("Authorization") == "Bearer local-placeholder"
        raise HTTPError(req.full_url, 429, "response header", None, None)

    monkeypatch.setattr(adapter._opener, "open", rate_limited)
    with pytest.raises(ProviderError, match="^Massive HTTP 429: wait for the quota") as error:
        adapter.fetch("AAPL", START, END)
    assert "local-placeholder" not in str(error.value)
