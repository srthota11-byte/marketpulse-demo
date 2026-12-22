"""Collect a bounded, public-only EDGAR projection without opening operational databases."""

import argparse
import json
import os
import re
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.error import HTTPError
from urllib.request import Request

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from market_anomaly.model import EASTERN
from market_anomaly.provider_security import TRANSPORT_ERRORS, provider_opener
from market_anomaly.terminal.catalyst_providers import (
    ACCESSION,
    SEC_DOCUMENT,
    EdgarClient,
    ProviderError,
    filing_rows,
)
from market_anomaly.terminal.catalysts import ITEMS

ISSUERS: dict[str, int] = {"AAPL": 320193, "TSLA": 1318605, "GOOG": 1652044}
TITLES = {
    "8-K": "Current report",
    "10-Q": "Quarterly report",
    "10-K": "Annual report",
    "4": "Insider transaction disclosure",
    "13D": "Beneficial ownership disclosure",
    "13G": "Beneficial ownership disclosure",
}
WINDOW_DAYS = 45
MAX_FILINGS = 240
MAX_BYTES = 256 * 1024
REQUEST_BUDGET = 12
ISSUERS_PER_REFRESH = 8
RETRY_BUDGET = REQUEST_BUDGET - ISSUERS_PER_REFRESH
MAX_ISSUERS = 100
STATE_BYTES = 25 * 1024 * 1024
MANIFEST_BYTES = 32 * 1024
TICKER_PATTERN = r"^[A-Z][A-Z0-9.-]{0,11}$"


class PublicRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    symbol: str = Field(pattern=TICKER_PATTERN)
    accession: str = Field(pattern=rf"^{ACCESSION.pattern}$")
    form: str = Field(pattern=r"^(?:8-K|10-Q|10-K|4|13D|13G)(?:/A)?$")
    filing_date: date
    first_observed: AwareDatetime
    accepted: AwareDatetime | None
    document: str | None = Field(pattern=rf"^{SEC_DOCUMENT.pattern}$")
    items: list[str] = Field(max_length=24)
    backfill: bool


class SourceStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    checked_at: AwareDatetime
    latest_success: AwareDatetime | None
    state: Literal["ok", "unavailable"]


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    source: Literal["SEC EDGAR"] = "SEC EDGAR"
    issuers: dict[str, SourceStatus] = Field(default_factory=dict, max_length=MAX_ISSUERS)
    filings: list[PublicRecord] = Field(default_factory=list, max_length=MAX_ISSUERS * MAX_FILINGS)
    bindings: dict[str, int] = Field(default_factory=dict, max_length=MAX_ISSUERS)


def stamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo is not None else None


def issuer_rows(client, symbol, cik, earliest, today):
    data, receipt = client.json(f"CIK{cik:010d}.json")
    tickers = data.get("tickers")
    if str(data.get("cik", "")).lstrip("0") != str(cik) or (
        not isinstance(tickers, list) or symbol not in tickers
    ):
        raise ProviderError("issuer metadata did not corroborate the configured security")
    envelope = data.get("filings")
    recent = envelope.get("recent") if isinstance(envelope, dict) else None
    if not isinstance(recent, dict) or not isinstance(recent.get("form"), list):
        raise ProviderError("issuer has no valid recent filings inventory")
    # EDGAR uses both legacy prefixed and bare ownership form names.
    normalized = {
        **recent,
        "form": [
            f"SC {form.strip()}"
            if isinstance(form, str) and re.fullmatch(r"13[DG](?:/A)?", form.strip())
            else form
            for form in recent["form"]
        ],
    }
    validation = Counter()
    rows = list(filing_rows(normalized, earliest, today, validation))
    if validation["invalid_records"]:
        raise ProviderError("issuer filing metadata contained invalid entries")
    return rows, receipt


def validate_issuers(issuers: dict[str, int]) -> None:
    if (
        not 1 <= len(issuers) <= MAX_ISSUERS
        or any(
            not isinstance(symbol, str)
            or not re.fullmatch(TICKER_PATTERN, symbol)
            or type(cik) is not int
            or not 1 <= cik <= 9_999_999_999
            for symbol, cik in issuers.items()
        )
        or len(set(issuers.values())) != len(issuers)
    ):
        raise ValueError("Invalid issuer catalog or duplicate CIK")


def read_issuer_config(path: Path) -> dict[str, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"active", "priority"}:
        raise ValueError("Invalid SEC issuer configuration")
    active, priority = data["active"], data["priority"]
    for cohort in (active, priority):
        if not isinstance(cohort, dict):
            raise ValueError("Invalid SEC issuer cohort")
        validate_issuers(cohort)
    if not ISSUERS.items() <= active.items() or not active.items() <= priority.items():
        raise ValueError(
            "Active issuers must preserve legacy bindings and belong to the priority list"
        )
    return active


def filing_order(row: PublicRecord):
    return row.filing_date, row.accepted or row.first_observed, row.accession, row.symbol


def validate_state(snapshot: Snapshot, issuers: dict[str, int]) -> None:
    counts = Counter(row.symbol for row in snapshot.filings)
    keys = {(row.symbol, row.accession) for row in snapshot.filings}
    bindings = snapshot.bindings or ISSUERS
    if (
        any(bindings.get(symbol) != issuers.get(symbol) for symbol in snapshot.issuers)
        or not snapshot.issuers.keys() <= issuers.keys()
        or not counts.keys() <= snapshot.issuers.keys()
        or any(count > MAX_FILINGS for count in counts.values())
        or len(keys) != len(snapshot.filings)
    ):
        raise ValueError("Prior SEC state does not match the configured issuer bindings")


def update(previous: Snapshot, client: EdgarClient, issuers=None) -> Snapshot:
    issuers = ISSUERS if issuers is None else issuers
    validate_issuers(issuers)
    validate_state(previous, issuers)
    if client.budget > REQUEST_BUDGET:
        raise ValueError("SEC client exceeds the approved request ceiling")
    checked_at = client.clock()
    today = checked_at.astimezone(EASTERN).date()
    earliest = today - timedelta(days=WINDOW_DAYS - 1)
    statuses = dict(previous.issuers)
    retained = {symbol: {} for symbol in issuers}
    for row in previous.filings:
        if row.filing_date >= earliest:
            retained[row.symbol][row.accession] = row
    # Stable order for equal times. Attempt time (including an issuer-level failure),
    # rather than last success, prevents a persistently failing issuer monopolizing a slot.
    oldest = datetime.min.replace(tzinfo=UTC)
    order = sorted(
        issuers, key=lambda symbol: statuses[symbol].checked_at if symbol in statuses else oldest
    )
    # Keep four requests available for the existing adapter's bounded retries.
    for symbol in order[:ISSUERS_PER_REFRESH]:
        if client.halted or len(client.requests) >= min(client.budget, REQUEST_BUDGET):
            break
        latest_success = statuses[symbol].latest_success if symbol in statuses else None
        known = retained[symbol]
        try:
            rows, receipt = issuer_rows(client, symbol, issuers[symbol], earliest, today)
        except ProviderError:
            statuses[symbol] = SourceStatus(
                checked_at=checked_at, latest_success=latest_success, state="unavailable"
            )
            continue
        statuses[symbol] = SourceStatus(checked_at=checked_at, latest_success=receipt, state="ok")
        updated = {}
        for day, form, accession, fields in rows:
            form = form.removeprefix("SC ").removeprefix("SCHEDULE ")
            if form.removesuffix("/A") not in TITLES:
                continue
            prior = known.get(accession)
            document = fields.get("primaryDocument")
            valid_document = (
                isinstance(document, str)
                and ".." not in document
                and SEC_DOCUMENT.fullmatch(document)
            )
            items = fields.get("items")
            item_codes = (
                list(dict.fromkeys(re.findall(r"\b[1-9]\.[0-9]{2}\b", items)))[:24]
                if isinstance(items, str)
                else []
            )
            updated[accession] = PublicRecord(
                symbol=symbol,
                accession=accession,
                form=form,
                filing_date=day,
                first_observed=prior.first_observed if prior else receipt,
                accepted=stamp(fields.get("acceptanceDateTime")),
                document=document if valid_document else None,
                items=item_codes,
                backfill=prior.backfill if prior else latest_success is None,
            )
        retained[symbol] = {
            row.accession: row
            for row in sorted(updated.values(), key=filing_order, reverse=True)[:MAX_FILINGS]
        }
    filings = sorted(
        (row for records in retained.values() for row in records.values()),
        key=filing_order,
        reverse=True,
    )
    return Snapshot(
        issuers=statuses, filings=filings, bindings={} if issuers == ISSUERS else issuers
    )


def read_previous(url: str) -> Snapshot:
    if not re.fullmatch(r"https://[a-z0-9-]+\.github\.io/[a-zA-Z0-9_-]+/edgar\.json", url):
        raise ValueError("Configure the exact GitHub Pages edgar.json URL")
    request = Request(url, headers={"Cache-Control": "no-cache"})
    with provider_opener().open(request, timeout=12) as response:
        body = response.read(STATE_BYTES + 1)
    if len(body) > STATE_BYTES:
        raise ValueError("Previous public snapshot exceeds the byte limit")
    return Snapshot.model_validate_json(body)


def write_json(path: Path, payload: str, limit: int):
    encoded = (payload + "\n").encode("utf-8")
    if len(encoded) > limit:
        raise ValueError("Public snapshot exceeds its byte limit")
    path.write_bytes(encoded)


def web_projection(snapshot: Snapshot):
    payload = snapshot.model_dump(mode="json", exclude={"bindings"})
    for row in payload["filings"]:
        form = row["form"].removesuffix("/A")
        categories = list(dict.fromkeys(ITEMS[item] for item in row["items"] if item in ITEMS))
        row["title"] = TITLES[form]
        row["categories"] = categories if form == "8-K" else []
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


def write_snapshot(output: Path, snapshot: Snapshot, issuers=None):
    issuers = ISSUERS if issuers is None else issuers
    validate_issuers(issuers)
    validate_state(snapshot, issuers)
    output.mkdir(parents=True, exist_ok=True)
    shards = output / "disclosures"
    shards.mkdir(exist_ok=True)
    state = snapshot.model_dump_json(exclude={"bindings"} if issuers == ISSUERS else None)
    write_json(output / "edgar.json", state, STATE_BYTES)
    summary = snapshot.model_copy(update={"filings": snapshot.filings[:MAX_FILINGS]})
    write_json(output / "disclosures.json", web_projection(summary), MAX_BYTES)
    partition = {symbol: [] for symbol in issuers}
    for row in snapshot.filings:
        partition[row.symbol].append(row)
    index = {"version": 1, "source": "SEC EDGAR", "issuers": {}}
    for symbol, cik in issuers.items():
        status = snapshot.issuers.get(symbol)
        index["issuers"][str(cik)] = {
            "symbol": symbol,
            "status": status.model_dump(mode="json") if status else None,
            "count": len(partition[symbol]),
        }
        if status:
            shard = Snapshot(issuers={symbol: status}, filings=partition[symbol])
            write_json(shards / f"{cik:010d}.json", web_projection(shard), MAX_BYTES)
    write_json(
        output / "disclosure-index.json",
        json.dumps(index, ensure_ascii=True, separators=(",", ":")),
        MANIFEST_BYTES,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--issuer-config", type=Path)
    previous = parser.add_mutually_exclusive_group(required=True)
    previous.add_argument("--previous-url")
    previous.add_argument("--previous-file", type=Path)
    previous.add_argument("--initialize", action="store_true")
    parser.add_argument("--expect-missing-url", help="Require a 404 before hosted initialization")
    args = parser.parse_args()
    if args.expect_missing_url and not args.initialize:
        parser.error("--expect-missing-url requires --initialize")
    try:
        issuers = read_issuer_config(args.issuer_config) if args.issuer_config else ISSUERS
        if args.initialize:
            if args.expect_missing_url:
                try:
                    read_previous(args.expect_missing_url)
                except HTTPError as exc:
                    if exc.code != 404:
                        raise
                    exc.close()
                else:
                    raise ValueError("A deployed snapshot already exists")
            snapshot = Snapshot()
        elif args.previous_file:
            with args.previous_file.open("rb") as handle:
                data = handle.read(STATE_BYTES + 1)
            if len(data) > STATE_BYTES:
                raise ValueError("Previous snapshot exceeds the byte limit")
            snapshot = Snapshot.model_validate_json(data)
        else:
            snapshot = read_previous(args.previous_url)
        client = EdgarClient(
            os.getenv("MARKETPULSE_SEC_USER_AGENT"), REQUEST_BUDGET, retry_budget=RETRY_BUDGET
        )
        started = time.monotonic()
        result = update(snapshot, client, issuers)
        elapsed_ms = round(1000 * (time.monotonic() - started))
        print(
            f"EDGAR collector elapsed_ms={elapsed_ms}; HTTP statuses: "
            f"{dict(Counter(row['status'] for row in client.requests))}"
        )
        refreshed = {
            symbol
            for symbol, status in result.issuers.items()
            if status.state == "ok" and status != snapshot.issuers.get(symbol)
        }
        if not refreshed:
            if not snapshot.issuers:
                parser.exit(1, "EDGAR unavailable. Initialization did not publish a snapshot.\n")
            print("EDGAR degraded: no successful refresh; retaining existing unexpired filings.")
        write_snapshot(args.output, result, issuers)
        previous_keys = {(row.symbol, row.accession) for row in snapshot.filings}
        for symbol, status in result.issuers.items():
            coverage = Counter(row.form for row in result.filings if row.symbol == symbol)
            new = sum(
                row.symbol == symbol
                and not row.backfill
                and (row.symbol, row.accession) not in previous_keys
                for row in result.filings
            )
            print(f"{symbol}: {status.state}; forms={dict(coverage)}; newly observed={new}")
        print(
            f"EDGAR: {len(result.filings)} filings, {len(client.requests)} requests, "
            f"{len(refreshed)} issuers refreshed"
        )
    except (ValidationError, ValueError, *TRANSPORT_ERRORS) as exc:
        parser.exit(1, f"Disclosure refresh stopped ({type(exc).__name__}).\n")


if __name__ == "__main__":
    main()
