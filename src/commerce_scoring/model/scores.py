"""Score storage records.

The entity model only *stores* scores; it knows nothing about how they are
computed. ``commerce_scoring.scoring`` writes these through ``CatalogRepository``. Every
result row points at the ``EnrichmentSnapshot`` it was computed from, so a
score is always reproducible and auditable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Tuple


class ScorePhase(str, Enum):
    PRE = "PRE"                         # computed on the PRE (unenriched) snapshot
    POST = "POST"                       # computed on the POST (enriched) snapshot
    PREDICTED_POST = "PREDICTED_POST"   # forecast of POST from PRE only (EVG)


@dataclass(frozen=True)
class ScoreMetric:
    """Registered metric definition (score_metric table)."""
    metric_key: str
    label: str
    kind: str                           # STATE | PAIRED | PREDICTIVE
    scale: float = 1.0
    version: str = "1"


@dataclass(frozen=True)
class ScoreRun:
    run_id: str
    tenant_id: str
    started_at: str
    finished_at: Optional[str] = None
    metrics: Tuple[str, ...] = ()
    pre_policy: Optional[str] = None
    post_policy: Optional[str] = None
    config_fingerprint: Optional[str] = None
    status: str = "COMPLETED"
    skipped: Tuple[Tuple[str, str], ...] = ()       # (metric, reason)
    warnings: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ScoreResult:
    result_id: str
    run_id: str
    item_id: str
    metric_key: str
    phase: ScorePhase
    value: float
    snapshot_id: Optional[str] = None
    mode: Optional[str] = None                      # PAIRED, SELF_PAIRED, STATE, PREDICTIVE
    details: dict = field(default_factory=dict, compare=False)
