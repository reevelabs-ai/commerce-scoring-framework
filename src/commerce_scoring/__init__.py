"""Commerce Scoring Framework — score product content before and after enrichment.

Layers (dependencies point inwards only)::

    channels   cli, rest                         <- delivery adapters
    service    ScoringService, DTOs, errors      <- use cases, channel-neutral
    scoring    engine, metrics, sources, sinks   <- metric plug-in contract
    ingest     schema, documents, mappings       <- data-driven onboarding
    model      layered catalog entities, views   <- SOURCE vs ENRICHED facts
    algorithms rvi, qai, pcc, evg                <- pure score math

Quick start::

    from commerce_scoring import ScoringService
    svc = ScoringService()
    report = svc.score_documents({"items": [...], "enrichments": [...]})
"""
__version__ = "2.1.0"

from .ingest import (  # noqa: E402
                    CatalogSchema,
                    DocumentLoader,
                    IngestProfile,
                    MarkdownMapping,
                    TabularMapping,
                    load_catalog_files,
                    load_documents,
)
from .model import (  # noqa: E402
                    CANDIDATE,
                    EFFECTIVE,
                    SOURCE_ONLY,
                    CatalogItem,
                    CatalogRepository,
                    InMemoryCatalogRepository,
                    Layer,
                    ReviewState,
                    ViewPolicy,
                    resolve_view,
                    take_snapshot,
)
from .scoring import (  # noqa: E402
                    CatalogScoreSink,
                    CatalogSubjectSource,
                    ItemScore,
                    JsonlScoreSink,
                    MetricAdapter,
                    MetricConfig,
                    MetricContext,
                    MetricKind,
                    MetricRegistry,
                    MetricsConfigRepository,
                    Mode,
                    Phase,
                    ScoreReport,
                    ScoringEngine,
                    ScoringProfile,
                    ScoringSubject,
                    StateMetric,
                    StaticSubjectSource,
                    SubjectPair,
                    SubjectSource,
                    default_registry,
                    register_metric,
)
from .service import CSFError, NotFoundError, ScoreRequest, ScoringService, ValidationError  # noqa: E402

__all__ = [n for n in dir() if not n.startswith("_")]
