"""Bounded read models over the existing recorder and research tables."""

import json
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException

from market_anomaly.model import Source, checked_symbol
from market_anomaly.operations.identity import Identity
from market_anomaly.research.contracts import Clock, Frame, Segment, Series
from market_anomaly.research.direction import Category, severity_for_score, severity_rank
from market_anomaly.research.replay import Method, ReplaySettings
from market_anomaly.research.storage import KEY_WHERE, canonical
from market_anomaly.research.workflow import load_slice, replay

from .catalysts import FOLLOWING_HOURS, PRECEDING_HOURS, related_matches
from .models import (
    Alert,
    Bars,
    Candle,
    CatalystHeadline,
    Event,
    EventDetail,
    Investigation,
    Page,
    Security,
    SourceInfo,
)

MAX_HISTORY_DAYS = 90
SOURCE_FIELDS = ("provider", "feed", "price_basis", "frame", "segment")


def symbol_value(value):
    try:
        return checked_symbol(value)
    except ValueError as error:
        raise HTTPException(422, "Invalid ticker symbol") from error


def source_info(source, frame, segment):
    parts = [source["provider"], source["feed"], source["price_basis"], str(frame), str(segment)]
    return SourceInfo(
        id="~".join(parts),
        provider=parts[0],
        feed=parts[1],
        price_basis=parts[2],
        frame=parts[3],
        segment=parts[4],
        kind=source["data_kind"],
    )


def from_series(series):
    return source_info(asdict(series.source), series.frame, series.segment)


def from_payload(series):
    return source_info(series["source"], series["frame"], series["segment"])


def all_sources(store):
    with store.connect() as db:
        rows = db.execute(
            """SELECT DISTINCT provider,feed,price_basis,frame,segment,data_kind
               FROM observation_versions ORDER BY provider,feed,frame,segment"""
        ).fetchall()
    return [source_info(dict(row), row["frame"], row["segment"]) for row in rows]


def source_choice(store, ident):
    result = next((item for item in all_sources(store) if item.id == ident), None)
    if result is None:
        raise HTTPException(404, "Market source is unavailable")
    return result


def source_key(source):
    return tuple(getattr(source, name) for name in SOURCE_FIELDS)


def select_series(store, ident, symbol, security_id=None):
    symbol = symbol_value(symbol)
    source = source_choice(store, ident)
    with store.connect() as db:
        records = db.execute(
            """SELECT DISTINCT security_id FROM observation_versions
               WHERE provider=? AND feed=? AND price_basis=? AND frame=? AND segment=?
               AND symbol=? ORDER BY security_id""",
            (*source_key(source), symbol),
        ).fetchall()
    ids = [row[0] for row in records]
    if security_id is not None:
        ids = [item for item in ids if item == security_id]
    if not ids:
        raise HTTPException(404, "No observations for this symbol and source")
    if len(ids) != 1:
        raise HTTPException(409, "Select a dated security identity")
    return Series(
        Source(source.provider, source.feed, source.price_basis, source.kind),
        symbol,
        Frame(source.frame),
        Segment(source.segment),
        ids[0],
    )


def metadata_for(store, provider, symbol, session, identity):
    quality = ["Provisional security identity"] if identity.startswith("provisional:") else []
    if session is None:
        return None, quality
    try:
        item = Identity(store).resolve(
            provider, symbol, date.fromisoformat(session), datetime.now(UTC)
        )
    except ValueError:
        return None, [*quality, "Conflicting dated metadata"]
    return (asdict(item) if item and item.security_id == identity else None), quality


def security_row(store, source, row):
    detail, quality = metadata_for(
        store, source.provider, row["symbol"], row["session"], row["security_id"]
    )
    prior = row.get("prior")
    return Security(
        id=row["security_id"],
        symbol=row["symbol"],
        name=detail["name"] if detail else None,
        source=source,
        price=row["close"],
        change=(row["close"] / prior - 1) if prior else None,
        dollar_volume=row["close"] * row["volume"],
        session=row["session"],
        observed_at=row["observed_at"],
        end=row["ends_at"],
        quality=quality,
    )


def latest_rows(store, source, symbols, limit, offset):
    condition = " AND symbol IN (" + ",".join("?" for _ in symbols) + ")" if symbols else ""
    parameters = (*source_key(source), *(symbols or ()))
    where = "provider=? AND feed=? AND price_basis=? AND frame=? AND segment=? AND complete=1"
    with store.connect() as db:
        total = db.execute(
            "SELECT COUNT(*) FROM (SELECT DISTINCT symbol,security_id FROM observation_versions "
            f"WHERE {where}{condition})",
            parameters,
        ).fetchone()[0]
        rows = db.execute(
            f"""WITH vintages AS (
                SELECT *,row_number() OVER (
                    PARTITION BY symbol,security_id,starts_at ORDER BY observed_at DESC
                ) AS version FROM observation_versions WHERE {where}{condition}
            ), ranked AS (
                SELECT *,row_number() OVER (
                    PARTITION BY symbol,security_id ORDER BY starts_at DESC
                ) AS newest,
                lead(close) OVER (
                    PARTITION BY symbol,security_id ORDER BY starts_at DESC
                ) AS prior FROM vintages WHERE version=1
            ) SELECT * FROM ranked WHERE newest=1 ORDER BY symbol,security_id LIMIT ? OFFSET ?""",
            (*parameters, limit, offset),
        ).fetchall()
    return Page[Security](
        items=[security_row(store, source, dict(row)) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


def bars(store, series, first, last, limit):
    if last and first and not 0 <= (last - first).days < MAX_HISTORY_DAYS:
        raise HTTPException(422, f"Choose at most {MAX_HISTORY_DAYS} calendar dates")
    with store.connect() as db:
        if last is None:
            value = db.execute(
                f"SELECT max(session) FROM observation_versions WHERE {KEY_WHERE}", series.key
            ).fetchone()[0]
            if value is None:
                raise HTTPException(404, "No observations for this security")
            last = date.fromisoformat(value)
        if first is None:
            first = date.fromordinal(max(1, last.toordinal() - MAX_HISTORY_DAYS + 1))
        if not 0 <= (last - first).days < MAX_HISTORY_DAYS:
            raise HTTPException(422, f"Choose at most {MAX_HISTORY_DAYS} calendar dates")
        rows = db.execute(
            f"""WITH vintages AS (
                 SELECT *,row_number() OVER (
                     PARTITION BY starts_at ORDER BY observed_at DESC
                 ) AS version FROM observation_versions WHERE {KEY_WHERE}
                 AND session BETWEEN ? AND ? AND complete=1
               ) SELECT * FROM vintages WHERE version=1 ORDER BY starts_at DESC LIMIT ?""",
            (*series.key, first.isoformat(), last.isoformat(), limit + 1),
        ).fetchall()
    candles = [
        Candle(
            start=row["starts_at"],
            end=row["ends_at"],
            observed_at=row["observed_at"],
            session=row["session"],
            open=row["open"],
            high=row["high"],
            low=row["low"],
            close=row["close"],
            volume=row["volume"],
            availability=row["availability"],
            revision=row["revised_at"],
        )
        for row in reversed(rows[:limit])
    ]
    source = from_series(series)
    if rows:
        summary = security_row(
            store, source, {**dict(rows[0]), "prior": rows[1]["close"] if len(rows) > 1 else None}
        )
    else:
        summary = Security(id=series.identity, symbol=series.symbol, source=source)
    return Bars(security=summary, candles=candles, more=len(rows) > limit)


def investigation(store, series):
    sample = bars(store, series, None, None, 2)
    summary = sample.security
    benchmark = None
    features = None
    metadata, _ = metadata_for(
        store,
        series.source.provider,
        series.symbol,
        summary.session.isoformat() if summary.session else None,
        series.identity,
    )
    actions = store.actions({series.identity}, datetime.now(UTC))[-25:]
    if summary.session is not None:
        benchmark_symbol = "SIM-BENCH" if series.source.data_kind == "synthetic" else "SPY"
        if series.symbol != benchmark_symbol:
            try:
                benchmark = select_series(store, summary.source.id, benchmark_symbol)
            except HTTPException:
                pass
        end = summary.session
        try:
            data = load_slice(
                store,
                (series,),
                end - timedelta(days=23),
                end,
                Clock.OBSERVED,
                benchmark=benchmark,
                cutoff=datetime.now(UTC),
                max_slots=22_000,
            )
            engine = replay(data, ReplaySettings(clock=Clock.OBSERVED), (Method.DIRECTIONAL,))
            feature = engine.latest_features.get(series)
            if feature:
                fields = asdict(feature)
                fields.pop("bar")
                fields["warnings"] = list(fields["warnings"])
                features = fields
                summary.relative_volume = feature.relative_volume
                summary.quality = list(dict.fromkeys([*summary.quality, *feature.warnings]))
        except (ValueError, IndexError):
            # A short cache or a calendar gap may leave the price usable without a baseline.
            pass
    return Investigation(
        security=summary,
        benchmark=bars(store, benchmark, None, None, 1).security if benchmark else None,
        features=json.loads(canonical(features)),
        metadata=json.loads(canonical(metadata)),
        actions=json.loads(canonical([asdict(item) for item in actions])),
    )


RECORDER_MODE = """
COALESCE((SELECT json_extract(log.payload,'$.mode') FROM acquisition_log log
          WHERE log.namespace=m.namespace AND log.operation='poll' ORDER BY log.id DESC LIMIT 1),
         'recorder')
"""
EVENTS = f"""
SELECT namespace,event_id,payload,{RECORDER_MODE} AS origin FROM monitor_events m
UNION ALL
SELECT run_id,event_id,payload,'historical replay' FROM research_events
"""
ALERTS = f"""
SELECT namespace,alert_id,event_id,detected_at,processed_at,payload,{RECORDER_MODE} AS origin
FROM monitor_alerts m
UNION ALL
SELECT a.run_id,a.alert_id,a.event_id,a.detected_at,r.created_at,a.payload,'historical replay'
FROM research_alerts a JOIN replay_runs r ON r.run_id=a.run_id
"""


def source_filter(alias, prefix, ident):
    if ident is None:
        return "", ()
    paths = ("source.provider", "source.feed", "source.price_basis", "frame", "segment")
    fields = " || '~' || ".join(f"json_extract({alias}.payload,'$.{prefix}.{p}')" for p in paths)
    return f" AND ({fields})=?", (ident,)


def event_object(row):
    value = json.loads(row["payload"])
    series = value["series"]
    source = from_payload(series)
    return Event(
        id=row["event_id"],
        namespace=row["namespace"],
        symbol=series["symbol"],
        security_id=series["security_id"],
        source=source,
        category=value["category"],
        state=value["state"],
        first_detection=value["first_detection"],
        latest_observation=value["latest_observation"],
        current_score=value["current_score"],
        peak_score=value["peak_score"],
        quality=value["warnings"],
        mode="synthetic" if source.kind == "synthetic" else row["origin"],
    )


def event_filter(source, symbol, state, namespace):
    clause, params = source_filter("e", "series", source)
    if namespace:
        clause += " AND e.namespace=?"
        params += (namespace,)
    if state == "active":
        clause += " AND json_extract(e.payload,'$.state')!='resolved'"
    elif state == "resolved":
        clause += " AND json_extract(e.payload,'$.state')='resolved'"
    if symbol:
        clause += " AND json_extract(e.payload,'$.series.symbol')=?"
        params += (symbol_value(symbol),)
    return clause, params


def event_categories(store, source, symbol, state, namespace):
    clause, params = event_filter(source, symbol, state, namespace)
    with store.connect() as db:
        rows = db.execute(
            f"""SELECT DISTINCT json_extract(e.payload,'$.category') AS category
                FROM ({EVENTS}) e WHERE 1=1{clause} ORDER BY category""",
            params,
        )
        return [row[0] for row in rows if row[0]]


def event_page(
    store,
    source,
    symbol,
    state,
    limit,
    offset,
    namespace=None,
    *,
    category=None,
    security_id=None,
    synthetic=None,
    start_at=None,
    end_at=None,
):
    clause, params = event_filter(source, symbol, state, namespace)
    conditions = [
        (category, "json_extract(e.payload,'$.category')=?"),
        (security_id, "json_extract(e.payload,'$.series.security_id')=?"),
        (
            start_at and start_at.isoformat(),
            "julianday(json_extract(e.payload,'$.first_detection'))>=julianday(?)",
        ),
        (
            end_at and end_at.isoformat(),
            "julianday(json_extract(e.payload,'$.first_detection'))<=julianday(?)",
        ),
    ]
    if synthetic is not None:
        conditions.append(
            (int(synthetic), "(json_extract(e.payload,'$.series.source.data_kind')='synthetic')=?")
        )
    for value, sql in conditions:
        if value is not None:
            clause += " AND " + sql
            params += (value,)
    query = f"FROM ({EVENTS}) e WHERE 1=1{clause}"
    with store.connect() as db:
        total = db.execute(f"SELECT count(*) {query}", params).fetchone()[0]
        rows = db.execute(
            f"""SELECT e.* {query} ORDER BY
             json_extract(e.payload,'$.latest_observation') DESC,e.event_id,e.namespace
             LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        ).fetchall()
    return Page[Event](
        items=[event_object(row) for row in rows], total=total, limit=limit, offset=offset
    )


def alert_object(store, row, latest):
    value = json.loads(row["payload"])
    bar = value["bar"]
    series, slot, signal = bar["series"], bar["slot"], value["signal"]
    source = from_payload(series)
    meta, warnings = metadata_for(
        store, source.provider, series["symbol"], slot["session"], series["security_id"]
    )
    features = value.get("monitor_features", {})
    severity = signal.get("severity") or severity_for_score(signal["score"])
    severity_rank(severity)
    return Alert(
        id=row["alert_id"],
        event_id=row["event_id"],
        namespace=row["namespace"],
        security=Security(
            id=series["security_id"],
            symbol=series["symbol"],
            name=meta["name"] if meta else None,
            source=source,
            price=bar["close"],
            change=features.get("recent_price_change"),
            relative_volume=features.get("relative_volume"),
            dollar_volume=bar["close"] * bar["volume"],
            session=slot["session"],
            observed_at=bar["observed_at"],
            end=slot["end"],
            quality=list(dict.fromkeys([*warnings, *signal["warnings"]])),
        ),
        latest_price=latest[0] if latest else None,
        latest_end=latest[1] if latest else None,
        category=signal["category"],
        severity=severity,
        score=signal["score"],
        state=row["state"],
        detected_at=row["detected_at"],
        event_first_detection=row["first_detection"],
        processed_at=row["processed_at"],
        reasons=signal["reasons"],
        components=signal["components"],
        mode="synthetic" if source.kind == "synthetic" else row["origin"],
    )


CATEGORY_GROUPS = {
    "emerging": (Category.EARLY, Category.SUSTAINED),
    "volume": (Category.VOLUME,),
    "spikes": (Category.SPIKE,),
    "exhaustion": (Category.EXHAUSTION,),
    "reversals": (Category.REVERSAL,),
    "general": (Category.DOWN, Category.VOLATILITY, Category.BASELINE),
}

DETECTION_PRICE = "CAST(json_extract(a.payload,'$.bar.close') AS REAL)"
DOLLARS = DETECTION_PRICE + " * CAST(json_extract(a.payload,'$.bar.volume') AS REAL)"
LATEST_FIELDS = (
    ("provider", "source.provider"),
    ("feed", "source.feed"),
    ("price_basis", "source.price_basis"),
    ("symbol", "symbol"),
    ("frame", "frame"),
    ("segment", "segment"),
    ("security_id", "security_id"),
)
LATEST_WHERE = " AND ".join(
    f"o.{column}=json_extract(a.payload,'$.bar.series.{path}')" for column, path in LATEST_FIELDS
)
PRICE = (
    f"COALESCE((SELECT o.close FROM observation_versions o WHERE {LATEST_WHERE} "
    "AND o.complete=1 ORDER BY o.starts_at DESC,o.observed_at DESC LIMIT 1),"
    f"{DETECTION_PRICE})"
)
RVOL = "CAST(json_extract(a.payload,'$.monitor_features.relative_volume') AS REAL)"
SCORE = "CAST(json_extract(a.payload,'$.signal.score') AS REAL)"
SYMBOL = "json_extract(a.payload,'$.bar.series.symbol')"
STATE = "json_extract(e.payload,'$.state')"
SORTS = {
    "score": SCORE,
    "symbol": SYMBOL,
    "price": PRICE,
    "dollar_volume": DOLLARS,
    "relative_volume": RVOL,
    "detected": "a.detected_at",
    "change": "CAST(json_extract(a.payload,'$.monitor_features.recent_price_change') AS REAL)",
}


def alert_page(
    store, filter_, limit, offset, *, symbols=None, event=None, alert=None, namespace=None
):
    clause, params = source_filter("a", "bar.series", filter_.source)
    for sql, value in (
        (SYMBOL + "=?", symbol_value(filter_.symbol) if filter_.symbol else None),
        (PRICE + ">=?", filter_.price),
        (DOLLARS + ">=?", filter_.dollar_volume),
        (RVOL + ">=?", filter_.relative_volume),
        (SCORE + ">=?", filter_.score),
        ("json_extract(a.payload,'$.signal.category')=?", filter_.category),
        ("a.alert_id=?", alert),
        ("a.namespace=?", namespace),
    ):
        if value is not None:
            clause += " AND " + sql
            params += (value,)
    if filter_.group:
        categories = CATEGORY_GROUPS[filter_.group]
        marks = ",".join("?" for _ in categories)
        clause += f" AND json_extract(a.payload,'$.signal.category') IN ({marks})"
        params += categories
    if symbols:
        clause += f" AND {SYMBOL} IN (" + ",".join("?" for _ in symbols) + ")"
        params += tuple(symbols)
    if filter_.state == "active":
        clause += f" AND {STATE}!='resolved'"
    elif filter_.state == "resolved":
        clause += f" AND {STATE}='resolved'"
    if filter_.clean:
        clause += """ AND json_array_length(json_extract(a.payload,'$.signal.warnings'))=0
            AND json_extract(a.payload,'$.bar.series.security_id') NOT LIKE 'provisional:%'"""
    if event:
        clause += " AND a.namespace=? AND a.event_id=?"
        params += event
    catalyst = filter_.catalyst
    if catalyst:
        clause += """
            AND EXISTS (
                SELECT 1 FROM context_records r JOIN context_categories c ON c.record_id=r.id
                WHERE r.security_id=json_extract(a.payload,'$.bar.series.security_id')
                AND r.synthetic =
                    (json_extract(a.payload,'$.bar.series.source.data_kind')='synthetic')
                AND r.reference_at BETWEEN
                    strftime('%Y-%m-%dT%H:%M:%f000+00:00',a.detected_at,?)
                    AND strftime('%Y-%m-%dT%H:%M:%f000+00:00',a.detected_at,?)
                AND c.category=?
            )"""
        params += (f"-{PRECEDING_HOURS} hours", f"+{FOLLOWING_HOURS} hours", catalyst)
    query = (
        f"FROM ({ALERTS}) a JOIN ({EVENTS}) e ON a.namespace=e.namespace "
        f"AND a.event_id=e.event_id WHERE 1=1{clause}"
    )
    order = SORTS[filter_.sort]
    direction = "ASC" if filter_.ascending else "DESC"
    with store.connect() as db:
        total = db.execute(f"SELECT count(*) {query}", params).fetchone()[0]
        rows = db.execute(
            f"""SELECT a.*, {STATE} AS state,
            json_extract(e.payload,'$.first_detection') AS first_detection {query}
            ORDER BY {order} IS NULL, {order} {direction},a.detected_at DESC,a.alert_id,a.namespace
            LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        ).fetchall()
        latest = {}
        items = []
        for row in rows:
            series = json.loads(row["payload"])["bar"]["series"]
            key = (
                series["source"]["provider"],
                series["source"]["feed"],
                series["source"]["price_basis"],
                series["symbol"],
                series["frame"],
                series["segment"],
                series["security_id"],
            )
            if key not in latest:
                latest[key] = db.execute(
                    f"""SELECT close,ends_at FROM observation_versions WHERE {KEY_WHERE}
                    AND complete=1 ORDER BY starts_at DESC,observed_at DESC LIMIT 1""",
                    key,
                ).fetchone()
            item = alert_object(store, row, latest[key])
            if filter_.include_context or catalyst:
                matches = related_matches(
                    db,
                    item.security.id,
                    item.detected_at,
                    synthetic=item.security.source.kind == "synthetic",
                    limit=1,
                    category=catalyst,
                )
                if matches:
                    record = matches[0].record
                    item.catalyst = CatalystHeadline(
                        id=record.id,
                        source=record.source,
                        category=catalyst or record.classifications[0].category,
                        headline=record.headline,
                        published_at=record.published_at,
                    )
            items.append(item)
    return Page[Alert](items=items, total=total, limit=limit, offset=offset)


def raw_event(db, namespace, ident):
    row = db.execute(
        f"SELECT * FROM ({EVENTS}) WHERE namespace=? AND event_id=?", (namespace, ident)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Event not found")
    return row


def event_record(store, namespace, ident):
    with store.connect() as db:
        return event_object(raw_event(db, namespace, ident))


def event_detail(store, namespace, ident, filter_, limit, offset):
    with store.connect() as db:
        row = raw_event(db, namespace, ident)
        if row["origin"] == "historical replay":
            table, key = "event_transitions", "run_id"
        else:
            table, key = "monitor_transitions", "namespace"
        condition = f"FROM {table} WHERE {key}=? AND event_id=?"
        total = db.execute(f"SELECT count(*) {condition}", (namespace, ident)).fetchone()[0]
        transitions = db.execute(
            f"SELECT payload {condition} ORDER BY sequence LIMIT ? OFFSET ?",
            (namespace, ident, limit, offset),
        ).fetchall()
    return EventDetail(
        event=event_object(row),
        alerts=alert_page(store, filter_, limit, offset, event=(namespace, ident)),
        transitions=Page(
            items=[json.loads(item[0]) for item in transitions],
            total=total,
            limit=limit,
            offset=offset,
        ),
    )
