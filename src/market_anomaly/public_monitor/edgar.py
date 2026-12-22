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

Symbol = Literal["AAPL", "TSLA", "GOOG"]
ISSUERS: dict[Symbol, int] = {"AAPL": 320193, "TSLA": 1318605, "GOOG": 1652044}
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


class PublicRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    symbol: Symbol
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
    issuers: dict[Symbol, SourceStatus] = Field(default_factory=dict, max_length=len(ISSUERS))
    filings: list[PublicRecord] = Field(default_factory=list, max_length=MAX_FILINGS)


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


def update(previous: Snapshot, client: EdgarClient) -> Snapshot:
    checked_at = client.clock()
    today = checked_at.astimezone(EASTERN).date()
    earliest = today - timedelta(days=WINDOW_DAYS - 1)
    statuses = dict(previous.issuers)
    old = {
        (row.symbol, row.accession): row for row in previous.filings if row.filing_date >= earliest
    }
    retained = {}
    for symbol, cik in ISSUERS.items():
        latest_success = statuses[symbol].latest_success if symbol in statuses else None
        known = {key: row for key, row in old.items() if key[0] == symbol}
        try:
            rows, receipt = issuer_rows(client, symbol, cik, earliest, today)
        except ProviderError:
            statuses[symbol] = SourceStatus(
                checked_at=checked_at, latest_success=latest_success, state="unavailable"
            )
            retained.update(known)
            continue
        statuses[symbol] = SourceStatus(checked_at=checked_at, latest_success=receipt, state="ok")
        for day, form, accession, fields in rows:
            form = form.removeprefix("SC ").removeprefix("SCHEDULE ")
            if form.removesuffix("/A") not in TITLES:
                continue
            key = (symbol, accession)
            prior = known.get(key)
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
            retained[key] = PublicRecord(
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
    filings = sorted(
        retained.values(),
        key=lambda row: (
            row.filing_date,
            row.accepted or row.first_observed,
            row.accession,
            row.symbol,
        ),
        reverse=True,
    )
    return Snapshot(issuers=statuses, filings=filings[:MAX_FILINGS])


def read_previous(url: str) -> Snapshot:
    if not re.fullmatch(r"https://[a-z0-9-]+\.github\.io/[a-zA-Z0-9_-]+/edgar\.json", url):
        raise ValueError("Configure the exact GitHub Pages edgar.json URL")
    request = Request(url, headers={"Cache-Control": "no-cache"})
    with provider_opener().open(request, timeout=12) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("Previous public snapshot exceeds the byte limit")
    return Snapshot.model_validate_json(body)


def write_snapshot(output: Path, snapshot: Snapshot):
    payload = snapshot.model_dump(mode="json")
    for row in payload["filings"]:
        form = row["form"].removesuffix("/A")
        categories = list(dict.fromkeys(ITEMS[item] for item in row["items"] if item in ITEMS))
        row["title"] = TITLES[form]
        row["categories"] = categories if form == "8-K" else []
        # Computed web fields are separate from the durable state validated on the next refresh.
    web = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    state = snapshot.model_dump_json()
    if max(len(web), len(state)) + 1 > MAX_BYTES:
        raise ValueError("Public snapshot exceeds its byte limit")
    output.mkdir(parents=True, exist_ok=True)
    for name, data in (("edgar.json", state), ("disclosures.json", web)):
        (output / name).write_text(data + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    previous = parser.add_mutually_exclusive_group(required=True)
    previous.add_argument("--previous-url")
    previous.add_argument("--previous-file", type=Path)
    previous.add_argument("--initialize", action="store_true")
    parser.add_argument("--expect-missing-url", help="Require a 404 before hosted initialization")
    args = parser.parse_args()
    if args.expect_missing_url and not args.initialize:
        parser.error("--expect-missing-url requires --initialize")
    try:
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
                data = handle.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("Previous snapshot exceeds the byte limit")
            snapshot = Snapshot.model_validate_json(data)
        else:
            snapshot = read_previous(args.previous_url)
        client = EdgarClient(os.getenv("MARKETPULSE_SEC_USER_AGENT"), REQUEST_BUDGET)
        started = time.monotonic()
        result = update(snapshot, client)
        elapsed_ms = round(1000 * (time.monotonic() - started))
        print(
            f"EDGAR collector elapsed_ms={elapsed_ms}; HTTP statuses: "
            f"{dict(Counter(row['status'] for row in client.requests))}"
        )
        if all(status.state != "ok" for status in result.issuers.values()):
            parser.exit(1, "EDGAR unavailable for all issuers. Prior publication retained.\n")
        write_snapshot(args.output, result)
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
            f"{sum(status.state == 'ok' for status in result.issuers.values())} issuers refreshed"
        )
    except (ValidationError, ValueError, *TRANSPORT_ERRORS) as exc:
        parser.exit(1, f"Disclosure refresh stopped ({type(exc).__name__}).\n")


if __name__ == "__main__":
    main()
