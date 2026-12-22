"""Bounded public EDGAR acquisition and offline financial news fixtures."""

import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Protocol
from urllib.error import HTTPError
from urllib.request import Request

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from market_anomaly.model import EASTERN, checked_symbol
from market_anomaly.operations.identity import Identity
from market_anomaly.provider_security import (
    MAX_JSON_BYTES,
    TRANSPORT_ERRORS,
    provider_opener,
    retry_delay,
)
from market_anomaly.research.storage import ResearchStore

from .catalysts import CatalystDraft, record_provider_run, save_catalysts, setup_context

SEC = "sec"
NEWS_FIXTURE = "synthetic-news"
SUBMISSIONS = "https://data.sec.gov/submissions/"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data/"
MAX_REQUESTS = 20
MAX_SPAN = timedelta(days=89)
MAX_ISSUERS = 5
FORMS = re.compile(
    r"(?:8-K|10-Q|10-K|6-K|20-F|40-F|S-(?:1|3|4)|F-(?:1|3|4)|"
    r"424B[1-8]|(?:SC |SCHEDULE )13[DG]|3|4|5|25(?:-NOTIS)?)(?:/A)?"
)
ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
FILING_FILE = re.compile(r"CIK[0-9]{10}-submissions-[0-9]{1,8}\.json")
SEC_SUBMISSION = re.compile(
    re.escape(SUBMISSIONS) + r"CIK[0-9]{10}(?:-submissions-[0-9]{1,8})?\.json"
)
SEC_INDEX = re.compile(re.escape(ARCHIVES) + rf"[0-9]{{1,10}}/{ACCESSION.pattern}-index\.html")
SEC_DOCUMENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,254}")
SEC_EVIDENCE = re.compile(re.escape(ARCHIVES) + r"([0-9]{1,10})/[A-Za-z0-9_./-]+")
ACCEPTANCE = re.compile(
    rb">\s*Accepted\s*</div>\s*<div\b[^>]*>\s*"
    rb"([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})\s*</div>",
    re.IGNORECASE,
)


def now_utc():
    return datetime.now(UTC)


class FilingBinding(BaseModel):
    """An operator-verified, date-bounded mapping to a specific security."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cik: int = Field(ge=1, le=9_999_999_999)
    symbol: str
    valid_from: date
    valid_to: date
    evidence_url: str = Field(max_length=2000)
    security_id: str | None = Field(default=None, min_length=1, max_length=128)
    market_provider: str | None = Field(default=None, min_length=1, max_length=40)

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value):
        return checked_symbol(value)

    @model_validator(mode="after")
    def validate_binding(self):
        if self.valid_to < self.valid_from:
            raise ValueError("SEC binding has reversed validity dates")
        match = SEC_EVIDENCE.fullmatch(self.evidence_url)
        if not match or int(match[1]) != self.cik or ".." in self.evidence_url:
            raise ValueError("SEC binding requires a dated EDGAR filing link for the same CIK")
        if bool(self.security_id) != bool(self.market_provider):
            raise ValueError("Provide both market_provider and security_id for local association")
        if self.security_id and self.security_id.startswith(
            ("provisional:", "synthetic:", "sec-cik:")
        ):
            raise ValueError("Local association requires an established dated market identity")
        return self

    @property
    def identity(self):
        return self.security_id or f"sec-cik:{self.cik}:{self.symbol}"


Bindings = TypeAdapter(Annotated[list[FilingBinding], Field(min_length=1, max_length=MAX_ISSUERS)])


def read_file(path: Path):
    with path.open("rb") as handle:
        data = handle.read(128_001)
    if len(data) > 128_000:
        raise ValueError("Acquisition input exceeds 128 KB")
    return json.loads(data)


def read_bindings(path: Path):
    try:
        return Bindings.validate_python(read_file(path))
    except (ValueError, OSError, RecursionError):
        raise ValueError("Invalid SEC binding file. See the provider setup guide.") from None


class ProviderError(Exception):
    """A sanitized failure safe to record without request details."""


def designated_agent(value: str | None):
    """Require an identified operator without echoing the contact in errors."""
    if (
        not value
        or len(value) > 512
        or not re.fullmatch(
            r"[ -~]+ [A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", value
        )
    ):
        raise ValueError("Set MARKETPULSE_SEC_USER_AGENT to your project name and contact email")
    address = value.split()[-1].lower()
    if address.rsplit("@", 1)[1].rstrip(".") in {"example.com", "example.org", "example.net"}:
        raise ValueError("Set MARKETPULSE_SEC_USER_AGENT to a real operator contact")
    return value


class EdgarClient:
    """One sequential SEC run with fixed pacing and a hard request ceiling."""

    def __init__(
        self,
        agent,
        budget,
        *,
        opener=None,
        retry_budget=None,
        monotonic=time.monotonic,
        sleep=time.sleep,
        clock=now_utc,
    ):
        self.agent = designated_agent(agent)
        if not 1 <= budget <= MAX_REQUESTS:
            raise ValueError(f"Select 1–{MAX_REQUESTS} SEC requests per run")
        self.budget = budget
        if retry_budget is not None and not 0 <= retry_budget <= budget:
            raise ValueError("SEC retry budget must be within the total request budget")
        self.remaining_retries = retry_budget
        self.open = opener or provider_opener().open
        self.monotonic = monotonic
        self.sleep = sleep
        self.clock = clock
        self.next_request = 0.0
        self.requests = []
        self.halted = False

    def fetch(self, url: str, *, index=False):
        destination = SEC_INDEX if index else SEC_SUBMISSION
        if not destination.fullmatch(url):
            raise ProviderError("unapproved SEC destination")
        for attempt in range(3):
            if self.halted:
                raise ProviderError("access paused by SEC response")
            if len(self.requests) >= self.budget:
                raise ProviderError("request budget exhausted")
            self.sleep(max(0, self.next_request - self.monotonic()))
            started = self.monotonic()
            self.next_request = started + 0.5
            request = Request(url, headers={"User-Agent": self.agent})
            status = "transport failure"
            retry = 2**attempt
            try:
                with self.open(request, timeout=15) as response:
                    status = response.status
                    # The acceptance stamp is in the index header. Never read the rest.
                    body = response.read(98_304 if index else MAX_JSON_BYTES + 1)
                    if len(body) > MAX_JSON_BYTES:
                        raise ProviderError("SEC JSON exceeds response size limit")
                return body, self.clock()
            except HTTPError as exc:
                status = exc.code
                retry = retry_delay((exc.headers or {}).get("Retry-After"), self.clock(), retry)
                exc.close()
                if status in (403, 429):
                    self.halted = True
                if status not in (408, 500, 502, 503, 504):
                    raise ProviderError(f"SEC HTTP {status}") from None
            except TRANSPORT_ERRORS:
                pass
            finally:
                self.requests.append(
                    {
                        "endpoint": "filing index" if index else "submissions",
                        "status": status,
                        "elapsed_ms": round(1000 * (self.monotonic() - started)),
                    }
                )
            if attempt == 2 or retry > 30 or len(self.requests) >= self.budget:
                raise ProviderError(f"SEC request failed ({status})")
            if self.remaining_retries is not None:
                if self.remaining_retries == 0:
                    raise ProviderError(f"SEC retry budget exhausted ({status})")
                self.remaining_retries -= 1
            self.sleep(retry)
        raise AssertionError("unreachable")

    def json(self, path):
        body, receipt = self.fetch(f"{SUBMISSIONS}{path}")
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            raise ProviderError("SEC response was not valid JSON") from None
        if not isinstance(data, dict):
            raise ProviderError("unexpected SEC submissions response")
        return data, receipt


def remote_binding(payload, binding):
    remote_cik = str(payload.get("cik", "")).lstrip("0")
    symbols = payload.get("tickers")
    if (
        remote_cik != str(binding.cik)
        or not isinstance(symbols, list)
        or binding.symbol not in symbols
        or not isinstance(payload.get("name"), str)
        or not payload["name"].strip()
        or not payload["name"].isprintable()
        or len(payload["name"]) > 240
    ):
        raise ProviderError("SEC submissions did not corroborate the CIK and current ticker")


def edgar_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def verified_acceptance(body):
    matches = set(ACCEPTANCE.findall(body))
    if len(matches) != 1:
        return None
    try:
        wall_time = datetime.fromisoformat(matches.pop().decode("ascii"))
    except ValueError:
        return None
    eastern = wall_time.replace(tzinfo=EASTERN)
    if eastern.utcoffset() != eastern.replace(fold=1).utcoffset():
        return None
    return eastern.astimezone(UTC)


def filing_rows(columns, start, end, report):
    if not isinstance(columns, dict):
        raise ProviderError("missing SEC filing columns")
    accessions = columns.get("accessionNumber")
    required = ("form", "filingDate")
    optional = ("acceptanceDateTime", "items", "primaryDocument")
    if not isinstance(accessions, list) or any(
        not isinstance(columns.get(key), list) or len(columns[key]) != len(accessions)
        for key in required
    ):
        raise ProviderError("invalid SEC filing columns")
    if any(
        key in columns
        and (not isinstance(columns[key], list) or len(columns[key]) != len(accessions))
        for key in optional
    ):
        raise ProviderError("invalid optional SEC filing columns")
    report["records_received"] += len(accessions)
    for index, accession in enumerate(accessions):
        filing_date = edgar_date(columns["filingDate"][index])
        form = columns["form"][index]
        if filing_date is None or not isinstance(form, str) or not isinstance(accession, str):
            report["invalid_records"] += 1
            continue
        form = form.strip().upper()
        if not start <= filing_date <= end or not FORMS.fullmatch(form):
            continue
        if not ACCESSION.fullmatch(accession):
            report["invalid_records"] += 1
            continue
        yield (
            filing_date,
            form,
            accession,
            {key: columns[key][index] for key in optional if key in columns},
        )


def make_filing(binding, company, filing_date, form, accession, fields, accepted):
    folder = f"{ARCHIVES}{binding.cik}/{accession.replace('-', '')}/"
    primary = fields.get("primaryDocument")
    if isinstance(primary, str) and SEC_DOCUMENT.fullmatch(primary):
        document = folder + primary
    else:
        document = f"{ARCHIVES}{binding.cik}/{accession}-index.html"
    raw_items = fields.get("items")
    items = re.findall(r"\b[1-9]\.[0-9]{2}\b", raw_items) if isinstance(raw_items, str) else []
    stamp = fields.get("acceptanceDateTime")
    stamp = stamp[:64] if isinstance(stamp, str) else ""
    return CatalystDraft(
        source=SEC,
        source_id=accession,
        kind="filing",
        security_id=binding.identity,
        symbol=binding.symbol,
        company=company,
        headline=f"{company} filed Form {form}",
        url=document,
        form=form,
        items=list(dict.fromkeys(items))[:32],
        accepted_at=accepted,
        acceptance_raw=stamp if stamp and stamp.isprintable() else None,
        filing_date=filing_date,
        attribution="U.S. Securities and Exchange Commission · EDGAR",
        restrictions="Filing metadata and official source link",
        evidence_url=binding.evidence_url,
    )


def local_binding(store, binding, filing_date, received_at):
    if not binding.security_id:
        return True
    dated = Identity(store).resolve(
        binding.market_provider, binding.symbol, filing_date, received_at
    )
    return bool(
        dated
        and dated.security_id == binding.security_id
        and any(
            item.source.provider == binding.market_provider
            and item.source.data_kind != "synthetic"
            and item.symbol == binding.symbol
            and item.security_id == binding.security_id
            for item in store.series()
        )
    )


def progress(store, binding, end=None):
    with store.connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS catalyst_sec_progress (
                cik INTEGER NOT NULL, symbol TEXT NOT NULL, security_id TEXT NOT NULL,
                valid_from TEXT NOT NULL, checked_through TEXT NOT NULL,
                PRIMARY KEY(cik,symbol,security_id,valid_from)
            )"""
        )
        key = (binding.cik, binding.symbol, binding.identity, binding.valid_from.isoformat())
        if end is not None:
            db.execute(
                """INSERT INTO catalyst_sec_progress VALUES (?,?,?,?,?)
                    ON CONFLICT DO UPDATE SET
                    checked_through=max(checked_through,excluded.checked_through)""",
                (*key, end.isoformat()),
            )
        row = db.execute(
            """SELECT checked_through FROM catalyst_sec_progress
                WHERE cik=? AND symbol=? AND security_id=? AND valid_from=?""",
            key,
        ).fetchone()
    return edgar_date(row[0]) if row else None


def saved_acceptance(store, binding, accession):
    with store.connect() as db:
        row = db.execute(
            """SELECT json_extract(payload,'$.accepted_at') FROM context_records
               WHERE source=? AND source_id=? AND security_id=?""",
            (SEC, accession, binding.identity),
        ).fetchone()
    return datetime.fromisoformat(row[0]) if row and row[0] else None


def filing_pages(client, binding, start, end):
    padded = f"{binding.cik:010}"
    payload, receipt = client.json(f"CIK{padded}.json")
    remote_binding(payload, binding)
    filings = payload.get("filings")
    if not isinstance(filings, dict) or not isinstance(filings.get("files", []), list):
        raise ProviderError("missing SEC submissions filing inventory")
    yield payload["name"], filings.get("recent"), receipt
    for entry in filings.get("files", []):
        if not isinstance(entry, dict):
            raise ProviderError("invalid SEC historical file reference")
        first, last = edgar_date(entry.get("filingFrom")), edgar_date(entry.get("filingTo"))
        filename = entry.get("name")
        if not first or not last or not isinstance(filename, str):
            raise ProviderError("invalid SEC historical file reference")
        if not FILING_FILE.fullmatch(filename) or not filename.startswith(f"CIK{padded}-"):
            raise ProviderError("SEC historical file reference did not match the verified CIK")
        if first <= end and last >= start:
            columns, receipt = client.json(filename)
            yield payload["name"], columns, receipt


def acquire_edgar(
    store: ResearchStore,
    bindings,
    client: EdgarClient,
    *,
    start=None,
    end=None,
    verify_acceptance=False,
    forward=False,
):
    if not 1 <= len(bindings) <= MAX_ISSUERS:
        raise ValueError(f"Select 1–{MAX_ISSUERS} SEC issuers")
    if any(
        len({getattr(item, field) for item in bindings}) != len(bindings)
        for field in ("cik", "symbol", "identity")
    ):
        raise ValueError("Use distinct SEC issuers, symbols, and security identities in a run")
    today = client.clock().astimezone(EASTERN).date()
    explicit = start is not None or end is not None
    if forward and (explicit or not verify_acceptance):
        raise ValueError("Forward context requires incremental dates and --verify-acceptance")
    if explicit and (
        start is None or end is None or not start <= end <= today or end - start > MAX_SPAN
    ):
        raise ValueError("Select an inclusive date range of up to 90 days ending today or earlier")
    setup_context(store)
    report = Counter(
        records_received=0,
        received=0,
        inserted=0,
        duplicates=0,
        updated=0,
        invalid_records=0,
        identity_rejected=0,
        missing_publication=0,
        missing_acceptance=0,
    )
    errors = []
    windows = []
    previous_dates = {
        binding.identity: None if explicit else progress(store, binding) for binding in bindings
    }
    if forward and any(previous is None for previous in previous_dates.values()):
        raise ValueError(
            "Run a historical baseline for each issuer before enabling forward context"
        )
    for binding in bindings:
        previous = previous_dates[binding.identity]
        last = min(end or today, binding.valid_to)
        default_start = previous - timedelta(days=2) if previous else last - timedelta(days=29)
        first = max(start or default_start, binding.valid_from)
        last = min(last, first + MAX_SPAN)
        if first > last or (
            not explicit and (today > binding.valid_to or today < binding.valid_from)
        ):
            errors.append(f"{binding.symbol}: date window outside the verified CIK binding")
            continue
        windows.append(
            {"symbol": binding.symbol, "start": first.isoformat(), "end": last.isoformat()}
        )
        try:
            for company, columns, receipt in filing_pages(client, binding, first, last):
                for filing_date, form, accession, fields in filing_rows(
                    columns, first, last, report
                ):
                    try:
                        matched = local_binding(store, binding, filing_date, receipt)
                    except ValueError:
                        matched = False
                    if not matched:
                        report["identity_rejected"] += 1
                        continue
                    accepted = saved_acceptance(store, binding, accession)
                    row_receipt = receipt
                    if verify_acceptance and accepted is None:
                        try:
                            index_url = f"{ARCHIVES}{binding.cik}/{accession}-index.html"
                            body, index_receipt = client.fetch(index_url, index=True)
                            accepted = verified_acceptance(body)
                            if accepted is None:
                                raise ProviderError("accepted time missing from EDGAR filing index")
                            row_receipt = max(receipt, index_receipt)
                        except ProviderError as exc:
                            if not errors or errors[-1] != f"{binding.symbol}: {exc}":
                                errors.append(f"{binding.symbol}: {exc}")
                    report["missing_publication"] += 1
                    report["missing_acceptance"] += accepted is None
                    draft = make_filing(
                        binding, company, filing_date, form, accession, fields, accepted
                    )
                    report.update(
                        save_catalysts(
                            store, [draft], received_at=row_receipt, historical=not forward
                        )
                    )
        except ProviderError as exc:
            errors.append(f"{binding.symbol}: {exc}")
            continue
        if not explicit and not report["invalid_records"] and not report["identity_rejected"]:
            progress(store, binding, last)
    result = dict(report)
    result.update(
        status=(
            "ok"
            if not errors and not report["identity_rejected"] and not report["invalid_records"]
            else "partial"
            if report["received"]
            else "unavailable"
        ),
        requests=client.requests,
        request_count=len(client.requests),
        errors=errors,
        windows=windows,
        historical=not forward,
    )
    record_provider_run(store, SEC, result)
    return result


@dataclass(frozen=True)
class NewsPage:
    drafts: tuple[CatalystDraft, ...]
    next_cursor: str | None


class NewsProvider(Protocol):
    source: str
    page_limit: int

    def page(self, symbol: str, start: datetime, end: datetime, cursor: str | None) -> NewsPage: ...


@dataclass(frozen=True)
class FixtureNews:
    """Offline news fixture includes overlapping pages to exercise deduplication."""

    drafts: tuple[CatalystDraft, ...]
    source: str = NEWS_FIXTURE
    page_limit: int = 5

    def page(self, symbol, start, end, cursor):
        matches = tuple(
            draft
            for draft in self.drafts
            if draft.symbol == symbol
            and (draft.published_at is None or start <= draft.published_at <= end)
        )
        offset = int(cursor) if cursor is not None else 0
        limit = 2 if offset == 0 else 3
        next_offset = offset + limit - 1
        return NewsPage(
            matches[offset : offset + limit],
            str(next_offset) if len(matches) > offset + limit else None,
        )


def acquire_news_fixture(store, provider: NewsProvider, symbol, start, end, *, clock=now_utc):
    symbol = checked_symbol(symbol)
    if (
        start.utcoffset() is None
        or end.utcoffset() is None
        or not timedelta(0) <= end - start <= MAX_SPAN
    ):
        raise ValueError("News fixture acquisition requires an offset-aware range up to 90 days")
    cursor = None
    visited = set()
    report = Counter(received=0, inserted=0, duplicates=0, updated=0)
    errors = []
    requests = 0
    for _ in range(min(provider.page_limit, 10)):
        try:
            requests += 1
            page = provider.page(symbol, start, end, cursor)
        except ProviderError:
            errors.append("fixture provider failed")
            break
        if len(page.drafts) > 100 or any(
            not item.synthetic
            or item.symbol != symbol
            or item.source != NEWS_FIXTURE
            or item.security_id != f"synthetic:{symbol}"
            for item in page.drafts
        ):
            errors.append("fixture provider returned an invalid record for the requested identity")
            break
        report.update(save_catalysts(store, page.drafts, received_at=clock(), historical=True))
        cursor = page.next_cursor
        if cursor is None:
            break
        if cursor in visited:
            errors.append("fixture provider repeated a cursor")
            break
        visited.add(cursor)
    else:
        errors.append("fixture provider page limit reached")
    result = dict(
        report, status="partial" if errors else "ok", request_count=requests, errors=errors
    )
    record_provider_run(store, provider.source, result)
    return result


def demo_record(source, source_id, kind, symbol, name, headline, publication, summary):
    return CatalystDraft(
        source=source,
        source_id=source_id,
        kind=kind,
        security_id=f"synthetic:{symbol}",
        symbol=symbol,
        company=name,
        headline=headline,
        summary=summary,
        published_at=datetime.fromisoformat(publication) if publication else None,
        attribution="MarketPulse synthetic fixture",
        restrictions="Project-authored synthetic demonstration content",
        synthetic=True,
    )


def demo_news():
    symbol, name = "SIM-SUSTAINED", "Sustained Materials (synthetic)"
    return FixtureNews(
        (
            demo_record(
                NEWS_FIXTURE,
                "demo-guidance",
                "news",
                symbol,
                name,
                "Sustained Materials raises full-year guidance",
                "2025-03-17T15:15:00+00:00",
                "Synthetic coverage of an upward revision to the company's revenue outlook.",
            ),
            demo_record(
                NEWS_FIXTURE,
                "demo-partnership",
                "news",
                symbol,
                name,
                "Sustained Materials signs commercial partnership",
                "2025-03-17T16:41:00+00:00",
                "Synthetic report on a signed distribution agreement.",
            ),
            demo_record(
                NEWS_FIXTURE,
                "demo-uncertain",
                "news",
                symbol,
                name,
                "Sustained Materials draws market attention",
                None,
                "Synthetic headline without a documented publication time.",
            ),
        )
    )


def seed_catalog(store):
    received_at = datetime(2025, 3, 17, 18, 0, tzinfo=UTC)
    acquire_news_fixture(
        store,
        demo_news(),
        "SIM-SUSTAINED",
        datetime(2025, 3, 16, tzinfo=UTC),
        received_at,
        clock=lambda: received_at,
    )
    disclosure = demo_record(
        "synthetic-disclosure",
        "demo-spike-earnings",
        "disclosure",
        "SIM-SPIKE",
        "Spike Systems (synthetic)",
        "Spike Systems reports quarterly earnings results",
        "2025-03-17T16:40:00+00:00",
        "Synthetic investor-relations release with quarterly financial results.",
    )
    result = save_catalysts(store, [disclosure], received_at=received_at, historical=True)
    record_provider_run(store, disclosure.source, dict(result, status="ok", request_count=0))
