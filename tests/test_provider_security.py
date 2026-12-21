import io
import ssl
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from http.client import IncompleteRead
from urllib.error import HTTPError
from urllib.request import HTTPSHandler

import pytest

from market_anomaly.provider_security import provider_opener, redacted_error
from market_anomaly.providers import MassiveProvider
from market_anomaly.providers import ProviderError as MassiveError
from market_anomaly.terminal.catalyst_providers import SUBMISSIONS, EdgarClient, ProviderError
from market_anomaly.validation.provider import ROOT, AcquisitionError, Alpaca


class Response(io.BytesIO):
    status = 200


class Offline:
    def __init__(self, output):
        self.output = output
        self.calls = 0

    def open(self, request, timeout):
        self.calls += 1
        if isinstance(self.output, Exception):
            raise self.output
        return Response(self.output)


def edgar(opener):
    return EdgarClient(
        "MarketPulse tests operator@fixture.invalid", 8, opener=opener.open, sleep=lambda _: None
    )


def test_edgar_client_limits_destinations_before_request():
    opener = Offline(b"{}")
    client = edgar(opener)
    with pytest.raises(ProviderError, match="unapproved SEC destination"):
        client.fetch("https://fixture.invalid/document.json")
    assert opener.calls == 0
    assert client.json("CIK0000000001.json")[0] == {}
    assert opener.calls == 1


@pytest.mark.parametrize("provider", ["alpaca", "sec", "massive"])
def test_provider_json_response_is_bounded(provider, monkeypatch):
    opener = Offline(b" " * 8_000_000 + b"{}")
    if provider == "alpaca":
        client = Alpaca("iex", keys=("fixture-id", "fixture-token"), opener=opener)
        error, request = AcquisitionError, lambda: client.page(ROOT, {})
    elif provider == "sec":
        client = edgar(opener)
        error, request = ProviderError, lambda: client.json("CIK0000000001.json")
    else:
        client = MassiveProvider("fixture-token")
        monkeypatch.setattr(client, "_opener", opener)
        url = "https://api.massive.com/v2/aggs/ticker/AAPL/range/1/day/2025-01-06/2025-01-07"
        error, request = MassiveError, lambda: client._page(url)
    with pytest.raises(error, match="response size limit"):
        request()
    assert opener.calls == 1


def test_alpaca_redacts_and_limits_incomplete_transport_retries():
    opener = Offline(IncompleteRead(b"synthetic-provider-detail"))
    client = Alpaca("iex", keys=("fixture-id", "fixture-token"), opener=opener, wait=lambda _: None)
    with pytest.raises(AcquisitionError, match="^transport disconnected$"):
        client.page(ROOT, {})
    assert opener.calls == 4


def test_edgar_redacts_and_limits_transient_provider_retries():
    opener = Offline(
        HTTPError(SUBMISSIONS, 503, "synthetic-provider-detail", {"Retry-After": "2"}, None)
    )
    client = edgar(opener)
    with pytest.raises(ProviderError, match=r"^SEC request failed \(503\)$"):
        client.json("CIK0000000001.json")
    assert opener.calls == 3


def test_alpaca_does_not_retry_before_provider_http_date():
    now = datetime(2025, 1, 6, 20, 0, tzinfo=UTC)
    retry = format_datetime(now + timedelta(minutes=5), usegmt=True)
    opener = Offline(HTTPError(ROOT, 429, "rate limited", {"Retry-After": retry}, None))
    delays = []
    client = Alpaca(
        "iex",
        keys=("fixture-id", "fixture-token"),
        opener=opener,
        wait=delays.append,
        now=lambda: now,
    )
    with pytest.raises(AcquisitionError, match="^rate limit$") as exception:
        client.page(ROOT, {})
    assert exception.value.status == 429
    assert opener.calls == 1
    assert delays == [0]


def test_diagnostics_redact_known_environment_values_and_contact(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "credential-id-fixture")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "credential+token/fixture")
    monkeypatch.setenv("MASSIVE_API_KEY", "credential-massive-fixture")
    monkeypatch.setenv("MARKETPULSE_SEC_USER_AGENT", "Fixture operator@fixture.invalid")
    error = ValueError(
        "diagnostic detail: credential-id-fixture credential%2Btoken%2Ffixture "
        "credential-massive-fixture\nFixture operator@fixture.invalid operator@fixture.invalid"
    )
    assert redacted_error(error) == "diagnostic detail: " + " ".join(["[redacted]"] * 5)


def test_provider_tls_checks_certs_without_inheriting_key_log_path(monkeypatch, tmp_path):
    keylog = tmp_path / "provider-tls-keys.log"
    monkeypatch.setenv("SSLKEYLOGFILE", str(keylog))
    opener = provider_opener()
    handler = next(item for item in opener.handlers if isinstance(item, HTTPSHandler))
    assert handler._context.check_hostname
    assert handler._context.verify_mode == ssl.CERT_REQUIRED
    assert not keylog.exists()
