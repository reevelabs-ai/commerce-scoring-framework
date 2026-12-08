"""Provenance and enrichment runs.

An ``EnrichmentActivity`` is one enrichment run (PROV-O Activity). Every
ENRICHED row points at the activity that wrote it plus a compact
``Provenance`` record (origin, agent, confidence, at). Activities also remember
the PRE snapshot they read, so a POST snapshot can always be traced back to the
exact unenriched view the enrichment saw.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Tuple

from .layers import Origin

_NS = uuid.UUID("6f1c2d0e-8a4b-5c7d-9e10-a1b2c3d4e5f6")


def new_id(*parts: object) -> str:
    """Deterministic id (uuid5) so re-ingesting the same data yields the same ids."""
    return str(uuid.uuid5(_NS, "|".join(str(p) for p in parts)))


class ActivityKind(str, Enum):
    LLM_ENRICHMENT = "LLM_ENRICHMENT"
    RULE = "RULE"
    USER_EDIT = "USER_EDIT"
    INGESTION = "INGESTION"


class ActivityStatus(str, Enum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class Provenance:
    provenance_id: str
    origin: Origin
    activity_id: Optional[str] = None
    agent: Optional[str] = None             # model + version, rule id, or user
    confidence: Optional[float] = None
    derived_from: Tuple[str, ...] = ()
    at: Optional[str] = None                # ISO-8601


@dataclass
class EnrichmentActivity:
    activity_id: str
    tenant_id: str
    kind: ActivityKind = ActivityKind.LLM_ENRICHMENT
    agent: Optional[str] = None             # e.g. model name + version
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    status: ActivityStatus = ActivityStatus.COMPLETED
    # PRE snapshot id per item that this run read. Filled by the
    # caller when it snapshots before enriching; empty for historic loads.
    input_snapshot_ids: dict = field(default_factory=dict)
    item_ids: set = field(default_factory=set)


@dataclass(frozen=True)
class IngestionRecord:
    """Minimal ingestion record: where the SOURCE layer came from."""
    ingestion_id: str
    tenant_id: str
    external_source: str
    source_format: str                      # CSV, JSON, XML ...
    received_at: Optional[str] = None
    record_count: int = 0
