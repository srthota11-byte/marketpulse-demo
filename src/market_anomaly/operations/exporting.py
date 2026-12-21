"""Permission-limited feature corpus with independent targets and content hashes."""

from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from market_anomaly.local_files import write_private_new
from market_anomaly.research.contracts import Clock
from market_anomaly.research.replay import Method, ReplayEngine, ReplaySettings
from market_anomaly.research.storage import canonical
from market_anomaly.validation.outcomes import PROFILES, label
from market_anomaly.validation.scenarios import generate

SCHEMA_VERSION = "causal-ohlcv-features-v1"


def synthetic_export(root: Path, *, seed: int = 40101, source: str = "synthetic") -> dict:
    """Use only project-generated input. There is no real-source export override."""
    if source != "synthetic":
        raise ValueError("Export of restricted or unverified market data is disabled")
    data = generate("development", count=2, seed=seed)
    universe = data.targets
    engine = ReplayEngine(
        data.slots,
        universe,
        (Method.DIRECTIONAL,),
        ReplaySettings(clock=Clock.OBSERVED),
        benchmark=data.benchmark,
    )
    engine.run(data.observations, data.actions, max(bar.observed_at for bar in data.observations))
    days = tuple(dict.fromkeys(slot.session for slot in data.slots))
    groups = {"train": days[:18], "validation": days[19:28], "test": days[29:]}
    features, labels = [], []
    for part, dates in groups.items():
        scope = tuple(slot for slot in data.slots if slot.session in dates)
        outcomes = label(
            data.observations, scope, universe, PROFILES["intraday-4pct-60m"], data.actions
        )
        events = {(outcome.series, outcome.anchor): outcome for outcome in outcomes.events}
        for at, feature in engine.feature_history:
            bar = feature.bar
            key = bar.series, bar.slot.start
            if key not in outcomes.assessable or feature.suppressed:
                continue
            if at > scope[-1].end:
                continue
            ident = f"{part}:{bar.series.identity}:{bar.slot.start.isoformat()}"
            record = {k: v for k, v in asdict(feature).items() if k not in ("bar", "warnings")}
            features.append(
                {
                    "sample_id": ident,
                    "partition": part,
                    "security_id": bar.series.identity,
                    "symbol": bar.series.symbol,
                    "observation_end": bar.slot.end,
                    "available_at": at,
                    "feed": bar.series.source.feed,
                    "quality": feature.warnings,
                    "schema": SCHEMA_VERSION,
                    "features": record,
                }
            )
            result = events.get(key)
            labels.append(
                {
                    "sample_id": ident,
                    "partition": part,
                    "event_anchor": bool(result),
                    "crossing": result.crossing_by if result else None,
                }
            )
    try:
        root.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        raise ValueError("Choose a new directory for this export.") from None
    manifest = {
        "kind": "project-generated synthetic fixture",
        "seed": seed,
        "permissions": "eligible for local software validation, no external market data",
        "feature_schema": SCHEMA_VERSION,
        "profile": asdict(PROFILES["intraday-4pct-60m"]),
        "chronological_partitions": groups,
        "embargo_sessions": 1,
        "samples": len(features),
        "files": {},
    }
    for name, value in (("features.jsonl", features), ("labels.jsonl", labels)):
        contents = "".join(canonical(row) + "\n" for row in value).encode()
        manifest["files"][name] = sha256(contents).hexdigest()
        write_private_new(root / name, contents)
    write_private_new(root / "manifest.json", (canonical(manifest) + "\n").encode())
    return manifest
