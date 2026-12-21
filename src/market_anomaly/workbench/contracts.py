"""Allowlisted lab contracts. Network clients and filesystem paths never enter a job."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SYMBOLS = ("SIM-ALFA", "SIM-BRAVO", "SIM-CHARLIE", "SIM-DELTA", "SIM-MARKET")
DATASETS = {"synthetic-v1": 2701, "synthetic-stress-v1": 2702}
MODEL_TASKS = {
    "frequency": ("movement", "direction"),
    "volatility": ("movement",),
    "zero": ("return",),
    "logistic": ("movement", "direction"),
    "ridge": ("return",),
}
STRATEGIES = {
    "S0": "Cash",
    "S1": "Buy and hold",
    "S2": "Equal-weight cohort",
    "S3": "Momentum",
    "S4": "Movement-filtered momentum",
    "S5": "Reversal",
    "S6": "Movement-filtered reversal",
    "S7": "Volume-filtered momentum",
    "S8": "Movement and volume",
    "S9": "Cross-sectional momentum",
    "S10": "AI-conditioned ranking",
}
UNAVAILABLE = {
    "XGBoost": ("Gradient-boosted trees", "Separate research runner", "offline research", "CPU"),
    "Kronos": (
        "Financial foundation model",
        "Mini, small and base tested with synthetic OHLCV",
        "previously benchmarked",
        "CPU / MPS",
    ),
    "Chronos-3": (
        "Sequence foundation model",
        "Tiny through base ran on CPU; MPS float64 failure",
        "previously benchmarked",
        "CPU",
    ),
    "TimesFM 2.5": (
        "Time-series foundation model",
        "Numeric price and quantile outputs",
        "previously benchmarked",
        "CPU / MPS",
    ),
    "TimesFM 3.0": (
        "Time-series foundation model",
        "Separate research checkpoint and terms",
        "research only",
        "MLX",
    ),
    "TabPFN v2": (
        "Tabular foundation classifier",
        "Terminal direction classification fixture",
        "previously benchmarked",
        "CPU",
    ),
    "Temporal CNN": (
        "Causal temporal convolutions",
        "Architecture prototype with synthetic inputs",
        "offline research",
        "CPU / MPS",
    ),
    "GRU": (
        "Gated recurrent network",
        "Separate experimental sequence adapter",
        "offline research",
        "CPU",
    ),
    "Compact transformer": (
        "Sequence attention",
        "Causal architecture prototype",
        "offline research",
        "CPU / MPS",
    ),
    "Chronos-3 large": (
        "Sequence foundation model",
        "Deferred under checkpoint budget",
        "deferred",
        None,
    ),
}


class JobConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    kind: Literal["model", "portfolio", "ranking"] = "model"
    dataset: Literal["synthetic-v1", "synthetic-stress-v1"] = "synthetic-v1"
    task: Literal["movement", "direction", "return"] = "movement"
    model: Literal["frequency", "volatility", "zero", "logistic", "ridge"] = "logistic"
    horizon: Literal[15, 30, 60] = 60
    context: Literal[12, 24] = 24
    features: Literal["price", "price-volume"] = "price"
    partition: Literal["development", "evaluation"] = "evaluation"
    information_delay: Literal[0, 15] = 15
    execution_delay: Literal[0, 5, 10, 15] = 0
    strategy: Literal["S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10"] = "S4"
    capital: Annotated[int, Field(ge=1000, le=100000)] = 10000
    position_size: Annotated[int, Field(ge=100, le=25000)] = 2500
    max_positions: Annotated[int, Field(ge=1, le=4)] = 2
    cost_bps: Annotated[int, Field(ge=0, le=100)] = 25
    symbols: tuple[Literal["SIM-ALFA", "SIM-BRAVO", "SIM-CHARLIE", "SIM-DELTA"], ...] = SYMBOLS[:-1]

    ranker: Literal["momentum", "lambdarank"] = "momentum"
    selection_count: Annotated[int, Field(ge=2, le=6)] = 4
    concentration_pct: Annotated[int, Field(ge=10, le=40)] = 25

    @field_validator("symbols")
    @classmethod
    def valid_symbols(cls, value):
        if not 1 <= len(value) <= len(SYMBOLS) - 1 or len(value) != len(set(value)):
            raise ValueError("Select one to four distinct synthetic securities")
        return tuple(sorted(value))

    @model_validator(mode="after")
    def compatible(self):
        if self.kind == "model" and self.task not in MODEL_TASKS[self.model]:
            raise ValueError("This model does not support the selected task")
        if self.kind == "portfolio" and self.position_size > self.capital:
            raise ValueError("Position size exceeds capital")
        if self.kind == "portfolio" and (self.model != "logistic" or self.task != "movement"):
            raise ValueError("Portfolio comparison uses its fixed logistic movement adapter")
        return self
