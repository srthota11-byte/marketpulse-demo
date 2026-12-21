"""Local, versioned corporate context, independent of detector evidence."""

import hashlib
import re
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field, ValidationInfo, field_validator

from market_anomaly.model import checked_symbol
from market_anomaly.operations.local import watchlists
from market_anomaly.research.storage import canonical

Kind = Literal["filing", "news", "disclosure"]
Timing = Literal["before_detection", "late_receipt", "after_detection", "uncertain"]
Category = Literal[
    "earnings",
    "guidance",
    "merger",
    "partnership",
    "product",
    "regulatory",
    "clinical",
    "fda",
    "analyst",
    "leadership",
    "financing",
    "split",
    "insider",
    "ownership",
    "litigation",
    "restructuring",
    "listing",
    "corporate-development",
    "unclassified",
]
Text = Annotated[str, Field(min_length=1, max_length=240)]
VERSION = "rules-v1"
PRECEDING_HOURS = 24
FOLLOWING_HOURS = 72

SCHEMA = """
CREATE TABLE IF NOT EXISTS context_records (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    security_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    kind TEXT NOT NULL,
    synthetic INTEGER NOT NULL,
    reference_at TEXT NOT NULL,
    published_at TEXT,
    first_observed_at TEXT NOT NULL,
    revision INTEGER NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(source,source_id,security_id)
);
CREATE INDEX IF NOT EXISTS context_identity_time
    ON context_records(security_id, reference_at);
CREATE INDEX IF NOT EXISTS context_publication
    ON context_records(published_at DESC, reference_at DESC, id);
CREATE INDEX IF NOT EXISTS context_source_time
    ON context_records(source, reference_at DESC);
CREATE TABLE IF NOT EXISTS context_revisions (
    id TEXT NOT NULL REFERENCES context_records(id),
    revision INTEGER NOT NULL,
    observed_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(id,revision)
);
CREATE TABLE IF NOT EXISTS context_categories (
    record_id TEXT NOT NULL REFERENCES context_records(id),
    category TEXT NOT NULL,
    PRIMARY KEY(record_id,category)
);
CREATE INDEX IF NOT EXISTS context_category_lookup ON context_categories(category,record_id);
CREATE TABLE IF NOT EXISTS context_provider_health (
    source TEXT PRIMARY KEY, status TEXT NOT NULL, checked_at TEXT NOT NULL, report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS context_notification_preferences (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS context_notifications (
    id TEXT PRIMARY KEY, record_id TEXT REFERENCES context_records(id),
    created_at TEXT NOT NULL, test INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS context_notice_time ON context_notifications(created_at DESC,id);
CREATE UNIQUE INDEX IF NOT EXISTS context_notice_record
    ON context_notifications(record_id) WHERE test=0;
"""


def setup_context(store):
    with store.connect() as db:
        db.executescript(SCHEMA)


def instant(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Context timestamps must include an explicit UTC offset")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


PUBLIC_HOST = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}", re.ASCII
)
PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".home", ".lan")


def safe_url(value: str | None, *, source: str | None = None) -> str | None:
    if not value or len(value) > 2000 or any(ord(char) < 33 for char in value) or "\\" in value:
        return None
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return None
    hostname = url.hostname or ""
    if (
        url.scheme != "https"
        or len(hostname) > 253
        or not PUBLIC_HOST.fullmatch(hostname)
        or hostname.endswith(PRIVATE_SUFFIXES)
        or url.username is not None
        or port not in (None, 443)
    ):
        return None
    if source == "sec" and (
        hostname != "www.sec.gov" or not url.path.startswith("/Archives/edgar/data/")
    ):
        return None
    return urlunsplit(url)


class CatalystDraft(BaseModel):
    source: Text
    source_id: Text
    kind: Kind
    security_id: Text
    symbol: Annotated[str, Field(min_length=1, max_length=22)]
    company: Text
    headline: Annotated[str, Field(min_length=1, max_length=500)]
    summary: Annotated[str | None, Field(max_length=1000)] = None
    url: str | None = None
    evidence_url: str | None = None
    form: Annotated[str | None, Field(max_length=32)] = None
    items: list[str] = Field(default_factory=list, max_length=32)
    filing_date: date | None = None
    accepted_at: datetime | None = None
    acceptance_raw: Annotated[str | None, Field(max_length=64)] = None
    published_at: datetime | None = None
    provider_published_at: datetime | None = None
    updated_at: datetime | None = None
    attribution: Text
    language: Annotated[str, Field(max_length=16)] = "en"
    restrictions: Annotated[str, Field(min_length=1, max_length=500)]
    synthetic: bool = False

    @field_validator("accepted_at", "published_at", "provider_published_at", "updated_at")
    @classmethod
    def utc_stamp(cls, value):
        return datetime.fromisoformat(instant(value)) if value is not None else None

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value):
        return checked_symbol(value)

    @field_validator("url", "evidence_url")
    @classmethod
    def validate_link(cls, value, info: ValidationInfo):
        return safe_url(value, source=info.data.get("source"))


class Classification(BaseModel):
    category: Category
    evidence: str
    method: str
    version: str = VERSION
    strength: Literal["explicit", "text-match", "insufficient"]
    reason: str


class Catalyst(CatalystDraft):
    id: str
    first_observed_at: datetime
    ingested_at: datetime
    revision_observed_at: datetime
    classifications: list[Classification]
    revision: int
    speculative: bool


class Match(BaseModel):
    record: Catalyst
    timing: Timing
    reason: str
    delta_minutes: float | None


class ContextEvidence(BaseModel):
    matches: list[Match]
    limitations: list[str]
    detection_at: datetime
    market: dict[str, str | float | None]


class ContextPreferences(BaseModel):
    enabled: bool = False
    category: Category | None = None
    watchlist: Annotated[str | None, Field(max_length=120)] = None


class ContextNotification(BaseModel):
    id: str
    record: Catalyst | None
    created_at: datetime
    test: bool


class ProviderHealth(BaseModel):
    source: str
    status: str
    checked_at: datetime | None = None
    report: dict | None = None


# SEC items identify disclosure subjects. An 8-K without an informative item remains unclassified.
ITEMS: dict[str, Category] = {
    "1.01": "corporate-development",
    "1.03": "restructuring",
    "2.01": "corporate-development",
    "2.02": "earnings",
    "2.03": "financing",
    "3.01": "listing",
    "3.02": "financing",
    "5.02": "leadership",
}
FORMS: tuple[tuple[str, Category], ...] = (
    (r"(?:10-[KQ])(?:/A)?", "earnings"),
    (r"(?:S-[13]|F-[13]|424B\d*)(?:/A)?", "financing"),
    (r"(?:SC |SCHEDULE )?13[DG](?:/A)?", "ownership"),
    (r"4(?:/A)?", "insider"),
)
PATTERNS: tuple[tuple[Category, str], ...] = (
    (
        "earnings",
        r"\b(?:quarterly (?:earnings )?results|financial results|earnings report|"
        r"reports (?:fourth|third|second|first) quarter)\b",
    ),
    (
        "guidance",
        r"\b(?:raises?|cuts?|updates?|withdraws?|provides?|lowers?) (?:[\w-]+ ){0,2}guidance\b",
    ),
    ("merger", r"\b(?:merger agreement|to acquire|agrees to buy|completed acquisition)\b"),
    (
        "partnership",
        r"\b(?:strategic partnership|commercial partnership|collaboration agreement)\b",
    ),
    ("product", r"\b(?:launches|unveils) (?:\w+ ){0,2}(?:product|platform|service)\b"),
    ("regulatory", r"\b(?:regulatory approval|regulator approves|regulator denies)\b"),
    ("clinical", r"\b(?:clinical trial|phase [123](?:b)? (?:trial|results)|topline results)\b"),
    ("fda", r"\b(?:fda approval|fda approves|complete response letter|fda clearance)\b"),
    ("analyst", r"\b(?:analyst upgrade|analyst downgrade|upgrades? to buy|downgrades? to sell)\b"),
    (
        "leadership",
        r"\b(?:appoints? (?:\w+ ){0,2}(?:ceo|cfo)|(?:ceo|cfo) resigns|"
        r"chief executive officer resigns)\b",
    ),
    (
        "financing",
        r"\b(?:public offering|registered direct offering|share offering|debt financing)\b",
    ),
    ("split", r"\b(?:reverse stock split|reverse split|stock split)\b"),
    ("insider", r"\b(?:insider purchase|insider sale)\b"),
    ("ownership", r"\b(?:beneficial ownership|major shareholder disclosure)\b"),
    ("litigation", r"\b(?:files lawsuit|class action lawsuit|litigation settlement)\b"),
    ("restructuring", r"\b(?:chapter 11|files for bankruptcy|restructuring plan)\b"),
    ("listing", r"\b(?:delisting notice|listing compliance|listing deficiency)\b"),
)
SPECULATIVE = re.compile(r"\b(?:rumou?rs?|speculation|may|might|could|reportedly|in talks)\b", re.I)


def classify(draft: CatalystDraft) -> tuple[list[Classification], bool]:
    matched: dict[str, Classification] = {}

    def add(category, evidence, method, strength, reason):
        matched.setdefault(
            category,
            Classification(
                category=category,
                evidence=evidence,
                method=method,
                strength=strength,
                reason=reason,
            ),
        )

    form = (draft.form or "").upper()
    if draft.kind == "filing":
        if form in {"8-K", "8-K/A"}:
            for item in draft.items:
                if item in ITEMS:
                    add(
                        ITEMS[item],
                        f"{form} item {item}",
                        "sec-item",
                        "explicit",
                        "EDGAR lists this item in the filing metadata.",
                    )
        for pattern, category in FORMS:
            if re.fullmatch(pattern, form):
                add(
                    category,
                    form,
                    "sec-form",
                    "explicit",
                    "The form describes the disclosure subject, without indicating price impact.",
                )
    text = " ".join((draft.headline, draft.summary or ""))
    speculative = bool(SPECULATIVE.search(text))
    for category, pattern in PATTERNS:
        if match := re.search(pattern, text, re.I):
            reason = (
                "The language is speculative. This tag identifies the topic only."
                if speculative
                else "A source phrase matched the published classification rule."
            )
            add(category, match.group(), "phrase", "text-match", reason)
    if not matched:
        add(
            "unclassified",
            "No specific disclosure rule matched",
            "fallback",
            "insufficient",
            "The available metadata does not establish a specific topic.",
        )
    return list(matched.values()), speculative


def _record_id(draft: CatalystDraft) -> str:
    return hashlib.sha256(
        canonical([draft.source, draft.source_id, draft.security_id]).encode()
    ).hexdigest()


def reference_timestamp(draft: CatalystDraft, received_at: datetime) -> datetime:
    # Dates without times are not converted into purported publication timestamps.
    return draft.published_at or draft.accepted_at or draft.provider_published_at or received_at


def read_preferences(db) -> ContextPreferences:
    row = db.execute(
        "SELECT payload FROM context_notification_preferences WHERE singleton=1"
    ).fetchone()
    return ContextPreferences.model_validate_json(row[0]) if row else ContextPreferences()


def save_preferences(store, value: ContextPreferences):
    if value.watchlist and value.watchlist not in watchlists(store):
        raise ValueError("Watchlist not found")
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO context_notification_preferences VALUES (1,?)",
            (value.model_dump_json(),),
        )


def duplicate_keys(record: Catalyst) -> set[tuple[str, str]]:
    keys = set()
    if record.url:
        link = urlsplit(record.url)._replace(query="", fragment="").geturl()
        keys.add(("url", link))
    if record.kind != "filing":
        headline = " ".join(re.findall(r"\w+", record.headline.casefold()))
        day = reference_timestamp(record, record.first_observed_at).date().isoformat()
        keys.add((day, headline))
    return keys


def add_notification(db, record, received_at):
    keys = duplicate_keys(record)
    recent = db.execute(
        """SELECT v.payload FROM context_notifications n
           JOIN context_records r ON r.id=n.record_id
           JOIN context_revisions v ON v.id=r.id AND v.revision=1
           WHERE r.security_id=? AND n.created_at>=?
           ORDER BY n.created_at DESC LIMIT 100""",
        (record.security_id, instant(received_at - timedelta(hours=24))),
    )
    if any(keys & duplicate_keys(Catalyst.model_validate_json(row[0])) for row in recent):
        return
    db.execute(
        "INSERT OR IGNORE INTO context_notifications VALUES (?,?,?,0)",
        (record.id, record.id, instant(received_at)),
    )


def save_catalysts(store, drafts, *, received_at: datetime, historical: bool = True) -> dict:
    setup_context(store)
    received = instant(received_at)
    report = {"received": 0, "inserted": 0, "duplicates": 0, "updated": 0}
    groups = watchlists(store) if not historical else {}
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        preference = read_preferences(db)
        for draft in drafts:
            report["received"] += 1
            ident = _record_id(draft)
            previous = db.execute(
                "SELECT first_observed_at,revision, payload FROM context_records WHERE id=?",
                (ident,),
            ).fetchone()
            first, revision = received, 1
            if previous:
                first, revision, old_payload = previous
                old = Catalyst.model_validate_json(old_payload)
                if any(
                    new_value != getattr(old, key) for key, new_value in draft.model_dump().items()
                ):
                    # Repeat historical pages may contain older copies of a revised news item.
                    if received_at < old.revision_observed_at or (
                        draft.updated_at and old.updated_at and draft.updated_at < old.updated_at
                    ):
                        report["duplicates"] += 1
                        continue
                    revision += 1
                else:
                    report["duplicates"] += 1
                    continue
            tags, speculative = classify(draft)
            record = Catalyst(
                **draft.model_dump(),
                id=ident,
                first_observed_at=first,
                ingested_at=datetime.now(UTC),
                revision_observed_at=received,
                classifications=tags,
                revision=revision,
                speculative=speculative,
            )
            payload = record.model_dump_json()
            db.execute(
                """INSERT INTO context_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,
                   reference_at=excluded.reference_at, published_at=excluded.published_at,
                   payload=excluded.payload""",
                (
                    ident,
                    draft.source,
                    draft.source_id,
                    draft.security_id,
                    draft.symbol,
                    draft.kind,
                    draft.synthetic,
                    instant(reference_timestamp(draft, datetime.fromisoformat(first))),
                    instant(draft.published_at) if draft.published_at else None,
                    first,
                    revision,
                    payload,
                ),
            )
            db.execute(
                "INSERT INTO context_revisions VALUES (?,?,?,?)",
                (ident, revision, received, payload),
            )
            db.execute("DELETE FROM context_categories WHERE record_id=?", (ident,))
            db.executemany(
                "INSERT INTO context_categories VALUES (?,?)",
                [(ident, tag.category) for tag in tags],
            )
            report["updated" if previous else "inserted"] += 1
            group = groups.get(preference.watchlist) if preference.watchlist else None
            recent_at = draft.published_at or (draft.accepted_at if draft.source == "sec" else None)
            if (
                not previous
                and not historical
                and not record.synthetic
                and preference.enabled
                and recent_at
                and timedelta(0) <= received_at - recent_at <= timedelta(hours=24)
                and (
                    not preference.category or preference.category in {tag.category for tag in tags}
                )
                and (
                    not preference.watchlist
                    or (group and draft.symbol in group["symbols"] and not group["quiet"])
                )
            ):
                add_notification(db, record, received_at)
    return report


def record_provider_run(store, source, report: dict):
    setup_context(store)
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO context_provider_health VALUES (?,?,?,?)",
            (
                source,
                report.get("status", "unknown"),
                instant(datetime.now(UTC)),
                canonical(report),
            ),
        )


def assess(record: Catalyst, detection: datetime) -> Match:
    published = record.published_at
    receipt = record.revision_observed_at
    if receipt <= detection and (published is None or published <= detection):
        timing, reason = "before_detection", "MarketPulse had received this version by detection."
    elif published is None:
        timing = "uncertain"
        reason = "Source publication time is unverified."
        if record.source == "sec":
            reason += " EDGAR acceptance does not establish dissemination."
    elif published > detection:
        timing, reason = "after_detection", "Source publication followed detection."
    else:
        timing, reason = (
            "late_receipt",
            "The source timestamp precedes detection. MarketPulse received this version afterward.",
        )
    delta = round((published - detection).total_seconds() / 60, 2) if published else None
    return Match(record=record, timing=timing, reason=reason, delta_minutes=delta)


def related_matches(
    db,
    security_id,
    detection,
    *,
    synthetic,
    before_hours=PRECEDING_HOURS,
    after_hours=FOLLOWING_HOURS,
    limit=8,
    category=None,
):
    start = instant(detection - timedelta(hours=before_hours))
    end = instant(detection + timedelta(hours=after_hours))
    rows = db.execute(
        """
        SELECT r.payload FROM context_records r
        WHERE security_id=? AND synthetic=? AND reference_at BETWEEN ? AND ?
        AND (? IS NULL OR EXISTS (
            SELECT 1 FROM context_categories c WHERE c.record_id=r.id AND c.category=?
        ))
        ORDER BY abs(julianday(reference_at) - julianday(?)), id LIMIT 200
        """,
        (security_id, synthetic, start, end, category, category, instant(detection)),
    ).fetchall()
    records = [Catalyst.model_validate_json(row[0]) for row in rows]

    def order(record):
        return (
            abs((reference_timestamp(record, record.first_observed_at) - detection).total_seconds())
            // 3600,
            record.source != "sec" and record.kind == "news",
            all(tag.strength == "insufficient" for tag in record.classifications),
            abs(
                (reference_timestamp(record, record.first_observed_at) - detection).total_seconds()
            ),
            record.id,
        )

    seen, matches = set(), []
    for record in sorted(records, key=order):
        keys = duplicate_keys(record)
        if seen & keys:
            continue
        seen.update(keys)
        matches.append(assess(record, detection))
        if len(matches) == limit:
            break
    return matches
