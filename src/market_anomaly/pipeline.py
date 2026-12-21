"""Operations shared by the CLI and dashboard."""

from dataclasses import dataclass
from datetime import UTC, date, datetime

from .config import Settings
from .detector import Alert, detect
from .features import Features, compute_features
from .model import EASTERN, normalize, sessions
from .provider_security import redacted_error
from .providers import SOURCES, Provider, ProviderError
from .store import IngestResult, Store


@dataclass(frozen=True)
class Scan:
    features: list[Features]
    missing: tuple[date, ...]
    alerts: list[Alert]
    newest_ingested_at: datetime | None


def ingest(store: Store, settings: Settings, provider: Provider) -> list[IngestResult]:
    """Ingest each configured symbol independently and record recoverable failures."""
    expected = sessions(settings.start, settings.end)
    if not expected:
        raise ValueError("No exchange sessions in the requested range")
    reports = []
    for symbol in settings.symbols:
        try:
            raw = provider.fetch(symbol, settings.start, settings.end)
            bars = normalize(raw, provider.source, symbol, expected)
            observed = {bar.session for bar in bars}
            missing = tuple(session for session in expected if session not in observed)
            result = IngestResult(symbol, len(bars), 0, missing)
            result = store.record_ingest(
                provider.source, settings.start, settings.end, result, bars
            )
        except (ProviderError, ValueError) as error:
            result = IngestResult(symbol, 0, 0, error=redacted_error(error))
            store.record_ingest(provider.source, settings.start, settings.end, result, [])
        reports.append(result)
    return reports


def scan(store: Store, settings: Settings, symbol: str, as_of: datetime) -> Scan:
    """Scan cached, completed daily bars as they could be seen on a simulated timeline."""
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    expected = tuple(
        day
        for day in sessions(settings.start, settings.end)
        if day < as_of.astimezone(EASTERN).date()
    )
    if not expected:
        return Scan([], (), [], None)
    bars, newest_ingested = store.load(
        SOURCES[settings.provider],
        symbol,
        expected[0],
        expected[-1],
    )
    features = compute_features(bars, expected, settings.detector)
    observed = {bar.session for bar in bars}
    missing = tuple(day for day in expected if day not in observed)
    alerts = [alert for row in features if (alert := detect(row, settings.detector))]
    alerts.sort(key=lambda alert: (-alert.score, alert.bar.session, alert.bar.symbol))
    return Scan(features, missing, alerts, newest_ingested)


def utc_now() -> datetime:
    return datetime.now(UTC)
