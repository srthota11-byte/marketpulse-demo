import json
from dataclasses import replace
from datetime import UTC, date, datetime

from streamlit.testing.v1 import AppTest

from market_anomaly.cli import main
from market_anomaly.config import load_settings
from market_anomaly.model import day_start
from market_anomaly.pipeline import ingest, scan
from market_anomaly.providers import ProviderError, SyntheticProvider
from market_anomaly.store import Store

AS_OF = datetime(2025, 5, 5, tzinfo=UTC)


def test_offline_end_to_end_and_idempotent_cli(demo_config, monkeypatch, capsys):
    def unexpected_provider_call(*args, **kwargs):
        raise AssertionError("Synthetic demo attempted an HTTP request")

    monkeypatch.setattr("urllib.request.OpenerDirector.open", unexpected_provider_call)
    args = ["demo", "--config", str(demo_config), "--json"]
    assert main(args) == 0
    first = json.loads(capsys.readouterr().out)
    assert [row["inserted"] for row in first["ingest"]] == [81, 81, 81, 81, 81, 79, 81]
    counts = {symbol: result["alerts"] for symbol, result in first["scan"].items()}
    assert list(counts.values()) == [0, 1, 1, 2, 6, 0, 0]
    assert first["scan"]["SIM-MISSING"]["missing"] == ["2025-02-18", "2025-02-19"]
    assert first["scan"]["SIM-ILLIQUID"]["zero_volume"] == 3
    assert first["scan"]["SIM-ILLIQUID"]["ready"] == 0
    assert first["new_alerts"] == 10
    highest = first["alerts"][0]
    assert highest["score"] == 100
    assert highest["session"] == "2025-03-06"
    assert highest["simulated_detection_at"] == "2025-03-07T05:00:00+00:00"
    assert main(args) == 0
    repeated = json.loads(capsys.readouterr().out)
    assert all(row["inserted"] == 0 for row in repeated["ingest"])
    assert repeated["new_alerts"] == 0
    assert first["alerts"] == repeated["alerts"]
    with Store(load_settings(demo_config).database).connect() as db:
        assert db.execute("SELECT COUNT(*) FROM bars").fetchone()[0] == 565
        assert db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 10
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_appending_future_bars_preserves_past_features_and_alerts(demo_config):
    settings = load_settings(demo_config)
    cutoff = date(2025, 3, 7)
    early = replace(settings, end=cutoff)
    store = Store(settings.database)
    provider = SyntheticProvider()
    ingest(store, early, provider)
    original = {symbol: scan(store, settings, symbol, AS_OF) for symbol in settings.symbols}
    ingest(store, settings, provider)
    for symbol, old in original.items():
        full = scan(store, settings, symbol, AS_OF)
        assert [row for row in full.features if row.bar.session <= cutoff] == old.features
        assert [row for row in full.alerts if row.bar.session <= cutoff] == old.alerts
    assert original["SIM-SPIKE"].alerts


def test_as_of_excludes_bar_until_next_eastern_midnight(demo_config):
    settings = load_settings(demo_config)
    store = Store(settings.database)
    ingest(store, settings, SyntheticProvider())
    before = scan(store, settings, "SIM-SPIKE", day_start(date(2025, 3, 6)))
    after = scan(store, settings, "SIM-SPIKE", day_start(date(2025, 3, 7)))
    assert before.alerts == []
    assert [alert.bar.session for alert in after.alerts] == [date(2025, 3, 6)]


def test_provider_failure_and_conflicting_revision_are_audited(demo_config):
    settings = load_settings(demo_config)
    store = Store(settings.database)
    original = SyntheticProvider()
    short = replace(settings, end=date(2025, 2, 4))
    ingest(store, short, original)

    class Broken(SyntheticProvider):
        def fetch(self, symbol, start, end):
            if symbol == "SIM-NORMAL":
                raise ProviderError("Synthetic transport failure")
            rows = super().fetch(symbol, start, end)
            if symbol == "SIM-SPIKE":
                rows[15] = replace(rows[15], volume=999999)
            return rows

    result = ingest(store, settings, Broken())
    assert result[0].error == "Synthetic transport failure"
    assert "revision conflicts" in result[1].error
    assert result[2].inserted > 0
    for symbol in ("SIM-NORMAL", "SIM-SPIKE"):
        assert (
            scan(store, short, symbol, AS_OF).features
            == scan(store, settings, symbol, AS_OF).features
        )
    with store.connect() as db:
        failures = db.execute("SELECT * FROM ingest_attempts WHERE status='error'").fetchall()
        assert len(failures) == 2
        assert all(row["inserted"] == 0 for row in failures)


def test_dashboard_select_run_rank_and_inspect(demo_config):
    settings = load_settings(demo_config)
    store = Store(settings.database)
    ingest(store, settings, SyntheticProvider())

    def dashboard(config_path):
        from market_anomaly.dashboard import app

        app(config_path)

    app = AppTest.from_function(dashboard, args=(demo_config,)).run(timeout=25)
    assert not app.exception
    assert "Synthetic data" in app.caption[0].value
    assert any("Run the detector" in item.value for item in app.info)
    app.selectbox[0].set_value("SIM-SPIKE").run()
    app.button[0].click().run()
    assert not app.exception
    assert not app.error
    assert app.success[0].value == "Alerts detected: 1 · New alerts saved: 1"
    assert app.dataframe[0].value.iloc[0]["score"] == 100
    assert list(app.dataframe[1].value["feature"]) == ["return_z", "volume_z", "momentum"]
    assert len(app.get("plotly_chart")) == 1
    app.button[0].click().run()
    assert app.success[0].value == "Alerts detected: 1 · New alerts saved: 0"
    app.selectbox[0].set_value("SIM-MISSING").run()
    assert app.metric[2].value == "2"
    assert any("Run the detector" in item.value for item in app.info)
