"""Loopback API for synthetic experiments, hosted by the existing terminal."""

import os
import sys
from importlib.util import find_spec
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .contracts import DATASETS, MODEL_TASKS, STRATEGIES, SYMBOLS, UNAVAILABLE, JobConfig
from .jobs import MAX_JOBS, RSS_LIMIT_KIB, TIMEOUT, Busy, JobStore


class Job(BaseModel):
    id: UUID
    created: float
    started: float | None
    ended: float | None
    state: str
    progress: int
    stage: str
    error: str | None
    peak_kib: int | None
    config: JobConfig
    result: dict | None


def ranking_available():
    if find_spec("lightgbm") is None:
        return False
    if sys.platform != "darwin":
        return True
    folders = (
        os.getenv("MARKETPULSE_OPENMP_DIR"),
        "/opt/homebrew/opt/libomp/lib",
        "/usr/local/opt/libomp/lib",
    )
    return any(folder and (Path(folder) / "libomp.dylib").is_file() for folder in folders)


def catalog(demo=False):
    architecture = {
        "frequency": "Training-partition event frequency",
        "volatility": "Gaussian trailing volatility",
        "zero": "Constant zero return",
        "logistic": "Regularized binary logistic regression",
        "ridge": "Regularized linear regression",
    }
    return {
        "demo_reset": demo,
        "ranking_available": ranking_available(),
        "datasets": [
            {"id": key, "seed": seed, "evidence": "synthetic", "sessions": 40}
            for key, seed in DATASETS.items()
        ],
        "symbols": SYMBOLS[:-1],
        "strategies": STRATEGIES,
        "models": [
            {
                "id": key,
                "architecture": architecture[key],
                "tasks": tasks,
                "availability": "available",
                "backend": "Local CPU / NumPy",
                "revision": "cpu-reference-v1",
                "features": ["price", "price-volume"],
                "license": "Project-authored synthetic demonstration",
                "integrity": "Runtime source; no downloaded weights",
                "research_only": True,
            }
            for key, tasks in MODEL_TASKS.items()
        ]
        + [
            {
                "id": "lambdarank",
                "architecture": "LightGBM LambdaRank, grouped by decision session",
                "availability": "available" if ranking_available() else "optional runtime",
                "tasks": ["ranking"],
                "backend": "Local CPU / LightGBM 4.7",
                "integrity": "Fit on frozen synthetic partitions; no downloaded weights",
            },
            {
                "id": "momentum",
                "architecture": "20-session trailing price return",
                "availability": "available",
                "tasks": ["ranking"],
                "backend": "Local CPU / NumPy",
            },
        ]
        + [
            {
                "id": key,
                "architecture": value[0],
                "availability": value[2],
                "reason": value[1],
                "backend": value[3],
                "research_only": True,
            }
            for key, value in UNAVAILABLE.items()
        ],
        "limits": {
            "one_active_worker": True,
            "timeout_s": TIMEOUT,
            "rss_limit_kib": RSS_LIMIT_KIB,
            "job_limit": MAX_JOBS,
        },
        "partitions": ["development", "evaluation"],
    }


def router(store: JobStore, *, demo=False):
    api = APIRouter(prefix="/api/workbench", tags=["research workbench"])

    def selected(key):
        job = store.rows(str(key))
        if job is None:
            raise HTTPException(404, "Experiment not found")
        return job

    def submit(config):
        if config.kind == "ranking" and config.ranker == "lambdarank" and not ranking_available():
            raise HTTPException(
                409, "Install the optional LambdaRank runtime and restart the demo."
            )
        try:
            return selected(store.submit(config))
        except Busy as exc:
            raise HTTPException(409, str(exc)) from None

    @api.get("/catalog")
    def options():
        return catalog(demo)

    @api.post("/demo/reset")
    def reset_demo():
        if not demo:
            raise HTTPException(404, "Reset is only available in demo mode")
        try:
            store.reset()
        except Busy as exc:
            raise HTTPException(409, str(exc)) from None
        return {"state": "ready"}

    @api.get("/jobs", response_model=list[Job])
    def jobs():
        return store.rows()

    @api.post("/jobs", status_code=202, response_model=Job)
    def launch(config: JobConfig):
        return submit(config)

    @api.get("/jobs/{key}", response_model=Job)
    def detail(key: UUID):
        return selected(key)

    @api.post("/jobs/{key}/cancel", response_model=Job)
    def cancel(key: UUID):
        selected(key)
        if not store.cancel(str(key)):
            raise HTTPException(409, "This experiment is no longer active")
        return selected(key)

    @api.post("/jobs/{key}/rerun", status_code=202, response_model=Job)
    def rerun(key: UUID):
        return submit(JobConfig.model_validate(selected(key)["config"]))

    @api.get("/jobs/{key}/config", response_model=JobConfig)
    def export(key: UUID):
        return selected(key)["config"]

    @api.get("/compare", response_model=list[Job])
    def compare(left: UUID, right: UUID):
        one, two = selected(left), selected(right)
        for job in (one, two):
            if job["state"] != "completed" or job["config"]["kind"] != "model":
                raise HTTPException(409, "Select two completed model experiments")
        keys = (
            "dataset",
            "task",
            "horizon",
            "context",
            "features",
            "partition",
            "information_delay",
            "execution_delay",
            "symbols",
        )
        hashes = ("dataset_sha256", "origins_sha256")
        if any(one["config"][k] != two["config"][k] for k in keys) or any(
            one["result"][k] != two["result"][k] for k in hashes
        ):
            raise HTTPException(
                409, "Compare only matching datasets, tasks, clocks and forecast origins"
            )
        return [one, two]

    return api
