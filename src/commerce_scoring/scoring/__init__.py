"""Scoring module: subjects, metric adapters, engine, sources and sinks.

    catalog model  ──snapshots──▶  CatalogSubjectSource  ──subjects──▶
    ScoringEngine + metric adapters (rvi, qai, pcc, evg)  ──report──▶  sinks
    (CatalogScoreSink writes ScoreRun/ScoreResult back into the model).

Only ``catalog_source`` and ``sinks.CatalogScoreSink`` touch
``commerce_scoring.model``; the engine and adapters work on model-agnostic
``ScoringSubject`` objects, so any other data source can plug in by
implementing the ``SubjectSource`` protocol.
"""
from . import adapters  # noqa: F401  (registers the built-in metrics)
from .catalog_source import CatalogSubjectSource, ScoringProfile, subject_from_snapshot
from .config import MetricConfig, MetricsConfigRepository
from .engine import ScoreReport, ScoringEngine
from .metric import ItemScore, MetricAdapter, MetricContext, MetricKind, Mode, StateMetric
from .registry import MetricRegistry, default_registry, register_metric
from .sinks import CatalogScoreSink, JsonlScoreSink, ScoreSink
from .sources import StaticSubjectSource, SubjectSource
from .subject import (
                      Phase,
                      ScoringSubject,
                      SubjectMedia,
                      SubjectPair,
                      SubjectSection,
                      build_dimensions,
)
