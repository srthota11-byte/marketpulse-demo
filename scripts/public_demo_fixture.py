"""Generate and validate the allowlisted synthetic browser demonstration fixture."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "frontend/fixtures/public-demo.json"
CHECKSUM = FIXTURE.with_suffix(".sha256")
PRICES = ("SIM-QUIET-VOLUME", "SIM-SPIKE")
FEES = (0, 5, 10, 25, 50)
RANKERS = ("lambdarank", "momentum")


def encode(data):
    return (
        json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def digest(data):
    return hashlib.sha256(encode(data)).hexdigest()


def fields(data, keys):
    return {key: data[key] for key in keys.split()}


def market():
    from fastapi.testclient import TestClient

    from market_anomaly.terminal.__main__ import seed_demo
    from market_anomaly.terminal.app import create_app

    def security(row):
        selected = fields(
            row, "id symbol name price change relative_volume dollar_volume session end"
        )
        selected["source"] = fields(
            row["source"], "id provider feed price_basis frame segment kind"
        )
        if row["symbol"] not in PRICES or selected["source"]["kind"] != "synthetic":
            raise ValueError("Outside the source-native synthetic fixture")
        return selected

    result = {}
    with TemporaryDirectory(prefix="marketpulse-public-fixture-") as folder:
        db = Path(folder) / "synthetic.sqlite3"
        seed_demo(db)
        with TestClient(create_app(db), base_url="http://127.0.0.1:8765") as client:
            sources = client.get("/api/sources").json()
            assert all(source["kind"] == "synthetic" for source in sources)
            source = next(row["id"] for row in sources if row["feed"] == "intraday-scenarios-v1")
            for symbol in PRICES:
                params = {"source": source, "symbol": symbol, "sort": "detected", "limit": 20}
                alerts = client.get("/api/anomalies", params=params).json()["items"]
                alerts = [a for a in alerts if a["category"] == "unusual volume activity"] or alerts
                alert = alerts[0]
                final = alert["security"]["end"][:10]
                bars = client.get(
                    f"/api/market/{symbol}/bars",
                    params={"source": source, "start": final, "end": final, "limit": 100},
                ).json()
                projection = fields(
                    alert,
                    "category score severity reasons components detected_at event_first_detection",
                )
                projection["security"] = security(alert["security"])
                result[symbol] = {
                    "bars": {
                        "security": security(bars["security"]),
                        "candles": [
                            fields(row, "start end observed_at open high low close volume")
                            for row in bars["candles"]
                        ],
                        "more": False,
                    },
                    "alert": projection,
                }
    return result


def experiment(config):
    from market_anomaly.workbench.engine import execute

    result = execute(config)
    setup = config.model_dump(mode="json")
    provenance = fields(
        result,
        "dataset_sha256 origins_sha256 source_sha256 model_revision seed rows "
        "fit_origins scored_origins",
    )
    return result, {"configuration_id": digest(setup), "config": setup, **provenance}


def generate():
    from market_anomaly.workbench.contracts import JobConfig

    result, info = experiment(JobConfig())
    supervised = {"provenance": info, **fields(result, "metrics baseline baseline_id")}
    ranking = {}
    for name in RANKERS:
        cases = {}
        for cost in FEES:
            result, info = experiment(JobConfig(kind="ranking", ranker=name, cost_bps=cost))
            cases[str(cost)] = {
                "provenance": info,
                "equity": [
                    fields(row, "day slot equity benchmark cash gross positions")
                    for row in result["equity"]
                ],
                "ledger": [
                    fields(row, "day symbol slot action cash")
                    | {k: row[k] for k in ("quantity", "fee", "price", "net", "reason") if k in row}
                    for row in result["ledger"]
                ],
                "expected": fields(
                    result["portfolio"], "initial final net_return_pct drawdown_pct"
                ),
                "equal_weight_net_pct": result["equal_weight"]["net_return_pct"],
            }
            if cost == 25:
                ranking[name] = fields(result, "metrics baseline ranking_snapshot partitions depth")
        ranking[name]["cases"] = cases
    return {
        "schema": 1,
        "evidence": "synthetic",
        "generator": "scripts/public_demo_fixture.py",
        "market": market(),
        "supervised": supervised,
        "ranking": ranking,
    }


def verify(raw, checksum):
    if len(raw) > 512 * 1024 or hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError("Public fixture digest or byte budget failed")
    data = json.loads(raw)
    if set(data) != {"schema", "evidence", "generator", "market", "supervised", "ranking"}:
        raise ValueError("Unexpected fixture section")
    if data["schema"] != 1 or data["evidence"] != "synthetic":
        raise ValueError("Fixture must identify the synthetic profile")
    if set(data["market"]) != set(PRICES) or set(data["ranking"]) != set(RANKERS):
        raise ValueError("Fixture outside the bounded roster")
    for symbol, scene in data["market"].items():
        bars = scene["bars"]
        if (
            bars["security"]["symbol"] != symbol
            or bars["security"]["source"]["kind"] != "synthetic"
            or not 1 <= len(bars["candles"]) <= 100
            or scene["alert"]["security"]["end"] not in {c["end"] for c in bars["candles"]}
        ):
            raise ValueError(f"Source or alert context mismatch for {symbol}")
    info = [data["supervised"]["provenance"]]
    for ranker, run in data["ranking"].items():
        if set(run["cases"]) != {str(cost) for cost in FEES}:
            raise ValueError("Unexpected cost grid")
        for cost, case in run["cases"].items():
            provenance = case["provenance"]
            config = provenance["config"]
            info.append(provenance)
            if config["ranker"] != ranker or config["cost_bps"] != int(cost):
                raise ValueError("Ranking case identity mismatch")
            expected = case["expected"]
            marks = case["equity"]
            peak = expected["initial"]
            max_drawdown = 0.0
            for mark in marks:
                peak = max(peak, mark["equity"])
                max_drawdown = max(max_drawdown, 100 * (1 - mark["equity"] / peak))
            if (
                len(marks) != 35
                or marks[-1]["equity"] != expected["final"]
                or marks[-1]["positions"] != 0
                or not math.isclose(max_drawdown, expected["drawdown_pct"], abs_tol=1e-8)
                or not math.isclose(
                    100 * (marks[-1]["equity"] / expected["initial"] - 1),
                    expected["net_return_pct"],
                    abs_tol=1e-8,
                )
                or any(not row["symbol"].startswith("SIM-") for row in case["ledger"])
            ):
                raise ValueError("Public replay did not reconcile")
    for meta in info:
        if meta["configuration_id"] != digest(meta["config"]):
            raise ValueError("Experiment configuration digest mismatch")
        sources = (
            ["ranking.py", "portfolio.py", "contracts.py"]
            if meta["config"]["kind"] == "ranking"
            else ["engine.py", "portfolio.py", "contracts.py"]
        )
        source_code = b"".join(
            (ROOT / "src/market_anomaly/workbench" / path).read_bytes() for path in sources
        )
        if meta["source_sha256"] != hashlib.sha256(source_code).hexdigest():
            raise ValueError("Generator source changed. Regenerate and review public fixtures.")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate", action="store_true")
    args = parser.parse_args()
    if args.generate:
        raw = encode(generate())
        checksum = hashlib.sha256(raw).hexdigest()
        verify(raw, checksum)
        FIXTURE.write_bytes(raw)
        CHECKSUM.write_text(f"{checksum}  {FIXTURE.name}\n")
    data = verify(FIXTURE.read_bytes(), CHECKSUM.read_text().split()[0])
    print(f"Verified {len(data['market'])} chart fixtures and 11 synthetic experiment runs.")


if __name__ == "__main__":
    main()
