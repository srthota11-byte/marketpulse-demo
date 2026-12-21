import stat
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from market_anomaly.terminal.app import create_app
from market_anomaly.workbench.contracts import JobConfig
from market_anomaly.workbench.engine import dataset, execute, inputs
from market_anomaly.workbench.jobs import MAX_JOBS, RSS_LIMIT_KIB, Busy, JobStore, supervise

HEADERS = {"origin": "http://127.0.0.1:8765", "x-marketpulse-client": "terminal"}


def until(fetch):
    stop = time.monotonic() + 12
    while time.monotonic() < stop:
        job = fetch()
        if job["state"] not in ("queued", "running"):
            return job
        time.sleep(0.035)
    raise AssertionError("Worker did not finish")


def test_input_validation_and_effective_scope():
    for bad in (
        {"dataset": "../sealed"},
        {"model": "python"},
        {"task": "return"},
        {"symbols": ["SPY"]},
        {"symbols": ["SIM-ALFA", "SIM-ALFA"]},
        {"kind": "portfolio", "capital": 1000, "position_size": 2000},
        {"kind": "portfolio", "task": "direction"},
        {"model_file": "/tmp/weights"},
    ):
        with pytest.raises(ValidationError):
            JobConfig.model_validate(bad)


def test_real_worker_http_backtest_comparison_and_restart(tmp_path):
    separate = tmp_path / "lab"
    db = tmp_path / "main.sqlite3"
    with TestClient(create_app(db, lab_dir=separate), base_url=HEADERS["origin"]) as client:
        assert client.get("/api/workbench/catalog").json()["datasets"][0]["id"] == "synthetic-v1"
        assert client.post("/api/workbench/jobs", json={}).status_code == 403
        assert (
            client.post(
                "/api/workbench/jobs", json={"weight_path": "/tmp/x"}, headers=HEADERS
            ).status_code
            == 422
        )
        first = client.post("/api/workbench/jobs", json={}, headers=HEADERS)
        assert first.status_code == 202
        ref = first.json()["id"]
        model = until(lambda: client.get(f"/api/workbench/jobs/{ref}").json())
        assert model["state"] == "completed"
        score = model["result"]
        assert score["scored_origins"] == 312 and score["evidence"] == "synthetic"
        assert 0 < score["metrics"]["roc_auc"] < 1
        assert 0 < score["peak_kib"] < RSS_LIMIT_KIB
        repeat = client.post(f"/api/workbench/jobs/{ref}/rerun", headers=HEADERS).json()["id"]
        run = until(lambda: client.get(f"/api/workbench/jobs/{repeat}").json())
        for key in ("dataset_sha256", "source_sha256", "origins_sha256", "metrics"):
            assert run["result"][key] == score[key]
        assert client.get(f"/api/workbench/compare?left={repeat}&right={ref}").status_code == 200
        started = client.post(
            "/api/workbench/jobs", json={"kind": "portfolio", "max_positions": 1}, headers=HEADERS
        )
        assert started.status_code == 202
        key = started.json()["id"]
    # The worker is detached from the application object and writes to the same tracked registry.
    with TestClient(create_app(db, lab_dir=separate), base_url=HEADERS["origin"]) as restarted:
        finished = until(lambda: restarted.get(f"/api/workbench/jobs/{key}").json())
        assert finished["state"] == "completed"
        result = finished["result"]
        assert result["portfolio"]["trades"] > 0
        assert all(mark["cash"] >= 0 and mark["positions"] <= 1 for mark in result["equity"])
        assert all(len(result[k]) > 1 for k in ("cost_sensitivity", "delay_sensitivity", "daily"))
        assert restarted.get(f"/api/workbench/compare?left={key}&right={ref}").status_code == 409
        for row in (row for row in result["ledger"] if row["action"] == "exit"):
            assert row["slot"] - row["entry"] == 12
            assert row["quantity"] > 0 and row["fee"] > 0
    assert stat.S_IMODE((separate / "experiments.sqlite3").stat().st_mode) == 0o600


def test_single_worker_cancel_and_stale_recovery(tmp_path):
    store = JobStore(tmp_path / "lab")
    key = store.reserve(JobConfig())
    with pytest.raises(Busy, match="already active"):
        store.reserve(JobConfig())
    assert store.cancel(key)
    supervise(store, key)
    assert store.rows(key)["state"] == "cancelled"
    stale = store.reserve(JobConfig())
    with store.db() as db:
        db.execute("UPDATE jobs SET created=0 WHERE id=?", (stale,))
    assert JobStore(store.root).rows(stale)["state"] == "interrupted"
    assert MAX_JOBS > 0


def test_synthetic_feature_clock_and_task_outputs():
    config = JobConfig(features="price-volume")
    raw, _ = dataset(config.dataset)
    features, origins = inputs(raw, config, "evaluation")
    altered = raw.copy()
    altered[34, :, 31:, :] *= 1.2
    replay, keys = inputs(altered, config, "evaluation")
    first = [i for i, (day, slot, *_) in enumerate(origins) if day == 34 and slot <= 30]
    assert first and [origins[i][:3] for i in first] == [keys[i][:3] for i in first]
    np.testing.assert_array_equal(features[first], replay[first])
    result = execute(JobConfig(model="ridge", task="return"))
    assert set(result["metrics"]) == {"mae_bps", "rmse_bps"}
    assert result["metrics"]["rmse_bps"] >= result["metrics"]["mae_bps"]
    direction = execute(JobConfig(task="direction", model="logistic"))
    assert 0 <= direction["metrics"]["roc_auc"] <= 1


def test_private_store_and_disabled_api(tmp_path):
    public = tmp_path / "static"
    public.mkdir()
    with pytest.raises(ValueError, match="outside"):
        create_app(tmp_path / "main.sqlite3", static_dir=public, lab_dir=public / "output")
    denied = tmp_path / "denied"
    denied.mkdir(mode=0o755)
    denied.chmod(0o755)
    with pytest.raises(ValueError, match="owner-only"):
        JobStore(denied)
    with TestClient(create_app(tmp_path / "bare.sqlite3"), base_url=HEADERS["origin"]) as client:
        assert client.get("/api/workbench/catalog").status_code == 404


def test_supervisor_memory_ceiling_and_passive_budget(tmp_path, monkeypatch):
    from market_anomaly.workbench import jobs
    from market_anomaly.workbench.portfolio import simulate

    store = JobStore(tmp_path / "lab")
    key = store.reserve(JobConfig())
    assert store.start(key)
    monkeypatch.setattr(jobs, "rss", lambda _: RSS_LIMIT_KIB + 1)

    class Child:
        pid = 1
        returncode = None

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9

        def wait(self):
            return self.returncode

    child = Child()
    jobs.monitor(store, key, child, store.root / "unused")
    assert child.returncode == -9
    assert "resident-memory limit" in store.rows(key)["error"]
    raw = np.full((2, 78, 5), 100.0)
    result = simulate(
        {"date": raw},
        {"date": {}},
        ("ABC", "SPY"),
        "S1",
        4,
        12,
        25,
        capital=10000,
        position_size=500,
        max_positions=1,
        constrain_passive=True,
    )
    entry = result.ledger[0]
    assert entry["value"] + entry["fee"] <= 500


def test_daily_ranking_causal_features_and_five_session_book():
    from market_anomaly.workbench import ranking

    dates, opened, close, volume = ranking.fixture()
    assert len(dates) == len(opened) == ranking.DAYS
    altered = close.copy()
    altered[ranking.SCORE.start + 1 :] *= 2
    np.testing.assert_array_equal(
        ranking.features(close, volume)[: ranking.SCORE.start + 1],
        ranking.features(altered, volume)[: ranking.SCORE.start + 1],
    )
    result = execute(JobConfig(kind="ranking", concentration_pct=20, selection_count=3))
    assert result["scored_origins"] == 360
    assert len(result["ranking_snapshot"]["rows"]) == 12
    assert sum(row["selected"] for row in result["ranking_snapshot"]["rows"]) == 3
    assert result["portfolio"]["unresolved_positions"] == 0
    assert all(mark["cash"] >= 0 and mark["positions"] <= 3 for mark in result["equity"])
    cash = 10_000.0
    first_budget = {}
    for row in result["ledger"]:
        if row["action"] == "entry":
            starting_cash = first_budget.setdefault(row["day"], cash)
            assert row["budget"] == pytest.approx(starting_cash * 0.20)
            assert row["value"] + row["fee"] <= row["budget"] + 0.01
        cash = row["cash"]
    assert all(
        row["slot"] - row["entry"] == 5 for row in result["ledger"] if row["action"] == "exit"
    )
    assert (
        result["cost_sensitivity"][0]["return_pct"] > result["cost_sensitivity"][-1]["return_pct"]
    )
    assert result["metrics"] != {}


def test_ranking_worker_and_scoped_demo_reset(tmp_path):
    separate = tmp_path / "demo"
    db = tmp_path / "market.sqlite3"
    with TestClient(
        create_app(db, lab_dir=separate, demo=True), base_url=HEADERS["origin"]
    ) as client:
        assert client.post("/api/workbench/demo/reset").status_code == 403
        bad = client.post(
            "/api/workbench/jobs", json={"kind": "ranking", "selection_count": 8}, headers=HEADERS
        )
        assert bad.status_code == 422
        started = client.post("/api/workbench/jobs", json={"kind": "ranking"}, headers=HEADERS)
        assert started.status_code == 202
        key = started.json()["id"]
        outcome = until(lambda: client.get(f"/api/workbench/jobs/{key}").json())
        assert outcome["state"] == "completed"
        assert outcome["result"]["evidence"] == "synthetic"
        assert client.post("/api/workbench/demo/reset", headers=HEADERS).status_code == 200
        assert client.get("/api/workbench/jobs").json() == []
        assert client.get(f"/api/workbench/jobs/{key}").status_code == 404
    assert db.exists()
    private = tmp_path / "private"
    JobStore(private)
    with pytest.raises(ValueError, match="empty directory"):
        create_app(db, lab_dir=private, demo=True)


def test_optional_lambda_rank_uses_actual_cpu_model(tmp_path):
    from market_anomaly.workbench.api import ranking_available

    if not ranking_available():
        pytest.skip("Optional LightGBM wheel or OpenMP runtime is not installed")
    site = create_app(tmp_path / "market.sqlite3", lab_dir=tmp_path / "lab")
    with TestClient(site, base_url=HEADERS["origin"]) as client:
        created = client.post(
            "/api/workbench/jobs",
            json={"kind": "ranking", "ranker": "lambdarank"},
            headers=HEADERS,
        )
        assert created.status_code == 202
        job = until(lambda: client.get(f"/api/workbench/jobs/{created.json()['id']}").json())
        assert job["state"] == "completed", job["error"]
        result = job["result"]
        assert result["fit_origins"] == 1068
        assert result["depth"] in (2, 4)
        assert result["metrics"] != result["baseline"]
