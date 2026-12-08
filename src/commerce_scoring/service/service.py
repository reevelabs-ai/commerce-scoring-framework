"""``ScoringService`` — the application layer every channel calls.

Ports and adapters: the core library (``model``, ``ingest``, ``scoring``,
``algorithms``) knows nothing about transports; this service exposes its use
cases as methods that take and return plain JSON-shaped values and raise only
``CSFError`` subclasses. The CLI, the REST app — and any future gRPC, queue or
serverless channel — are thin adapters that translate their own I/O into these
calls. Adding a channel never touches scoring code; adding a metric never
touches a channel.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, List, Optional

from ..ingest import CatalogSchema, DocumentLoader
from ..model import CANDIDATE, EFFECTIVE, InMemoryCatalogRepository, ReviewState
from ..scoring import (
    CatalogScoreSink,
    CatalogSubjectSource,
    MetricRegistry,
    MetricsConfigRepository,
    Phase,
    ScoreReport,
    ScoringEngine,
    ScoringProfile,
    ScoringSubject,
    StaticSubjectSource,
    SubjectPair,
    default_registry,
)
from .catalogs import Catalog, CatalogStore, InMemoryCatalogStore
from .dto import CatalogSpec, ReviewRequest, ScoreRequest, dimension_pairs, dims, documents
from .errors import NotFoundError, ValidationError


def _metrics_config(doc: Optional[dict]) -> MetricsConfigRepository:
    if doc is None:
        return MetricsConfigRepository.default()
    try:
        return MetricsConfigRepository.from_dict({"metrics": doc})
    except TypeError as e:
        raise ValidationError(f"invalid metrics config: {e}") from None


def report_to_dict(report: ScoreReport, *, debug: bool = False) -> dict:
    out = report.to_dict()
    if not debug:                    # drop tracebacks; keep the one-line reasons
        out["warnings"] = [w for w in out["warnings"] if "\n" not in w]
    out["items"] = {sid: p.label for sid, p in report.pairs.items()}
    return out


class ScoringService:
    def __init__(self, store: Optional[CatalogStore] = None, *,
                 registry: MetricRegistry = default_registry,
                 max_items_per_request: int = 10_000):
        self.store = store or InMemoryCatalogStore()
        self.registry = registry
        self.max_items = max_items_per_request

    # ================================================================== metadata
    def list_metrics(self) -> List[dict]:
        out = []
        for key in self.registry.keys():
            try:
                ad = self.registry.create(key)
            except Exception:                       # factory needs options: list key only
                out.append({"key": key})
                continue
            out.append({"key": key, "label": ad.label, "kind": ad.kind.value,
                        "scale": ad.scale,
                        "required_phases": sorted(p.value for p in ad.required_phases),
                        "uses": list(ad.uses), "self_paired": ad.supports_self_paired})
        return out

    # ================================================================== catalogs
    def create_catalog(self, spec: Any) -> dict:
        spec = spec if isinstance(spec, CatalogSpec) else CatalogSpec.from_dict(spec)
        try:
            schema = CatalogSchema.from_dict(spec.schema)
            profile = ScoringProfile.from_dict(spec.scoring)
        except (KeyError, TypeError, ValueError) as e:
            raise ValidationError(f"invalid catalog spec: {e}") from None
        cat = self.store.create(spec.catalog_id, schema, profile, _metrics_config(spec.metrics))
        return self.describe_catalog(cat.catalog_id)

    def list_catalogs(self) -> List[str]:
        return self.store.list()

    def delete_catalog(self, catalog_id: str) -> None:
        self.store.delete(catalog_id)

    def describe_catalog(self, catalog_id: str) -> dict:
        cat = self.store.get(catalog_id)
        with cat.lock:
            items = list(cat.repo.items())
            return {"catalog_id": cat.catalog_id, "tenant_id": cat.schema.tenant_id,
                    "items": len(items),
                    "enrichment_states": dict(Counter(i.enrichment_state().value
                                                      for i in items)),
                    "activities": sorted(getattr(cat.repo, "activities", {}) or ()),
                    "metrics": cat.metrics.keys(),
                    "runs": sorted(getattr(cat.repo, "runs", {}) or ())}

    def add_items(self, catalog_id: str, docs: Any) -> dict:
        cat = self.store.get(catalog_id)
        docs = self._cap(documents(docs, "items"))
        with cat.lock:
            ids = DocumentLoader(cat.repo, cat.schema).load_items(docs)
        return {"created": len(ids), "skipped_existing": len(docs) - len(ids), "item_ids": ids}

    def add_enrichments(self, catalog_id: str, docs: Any, *,
                        review_state: str = "PROPOSED", batch_label: str = "enrichment") -> dict:
        cat = self.store.get(catalog_id)
        docs = self._cap(documents(docs, "enrichments"))
        state = self._state(review_state)
        with cat.lock:
            return DocumentLoader(cat.repo, cat.schema).apply_enrichments(
                docs, review_state=state, batch_label=batch_label)

    def load_files(self, catalog_id: str, profile, *, csv_path: Optional[str] = None,
                   markdown_dir: Optional[str] = None, limit: Optional[int] = None,
                   require_enriched: bool = False, batch_label: str = "enrichment") -> dict:
        """Local-file ingestion (CLI, batch jobs). Not exposed over the network."""
        from ..ingest import load_catalog_files
        cat = self.store.get(catalog_id)
        profile.schema = cat.schema
        with cat.lock:
            try:
                return load_catalog_files(cat.repo, profile, csv_path=csv_path,
                                          markdown_dir=markdown_dir, limit=limit,
                                          require_enriched=require_enriched,
                                          batch_label=batch_label)
            except (OSError, ValueError) as e:
                raise ValidationError(str(e)) from None

    def review(self, catalog_id: str, request: Any) -> dict:
        cat = self.store.get(catalog_id)
        req = request if isinstance(request, ReviewRequest) else ReviewRequest.from_dict(request)
        with cat.lock:
            changed = sum(item.review(req.state, activity_id=req.activity_id)
                          for item in cat.repo.items(req.item_ids))
        return {"rows_updated": changed, **self.describe_catalog(catalog_id)}

    # ================================================================== scoring
    def score_catalog(self, catalog_id: str, request: Any = None) -> dict:
        cat = self.store.get(catalog_id)
        req = request if isinstance(request, ScoreRequest) else ScoreRequest.from_dict(request)
        with cat.lock:
            report = self._run(cat, req)
        return report_to_dict(report, debug=req.debug)

    def run_report(self, catalog: Catalog, request: ScoreRequest) -> ScoreReport:
        """Python-channel escape hatch: the full ``ScoreReport`` object."""
        with catalog.lock:
            return self._run(catalog, request)

    def get_run(self, catalog_id: str, run_id: str) -> dict:
        cat = self.store.get(catalog_id)
        runs = getattr(cat.repo, "runs", {})
        if run_id not in runs:
            raise NotFoundError(f"run {run_id!r} not found in catalog {catalog_id!r}")
        run = runs[run_id]
        return {"run": dict(run.__dict__, skipped=dict(run.skipped), metrics=list(run.metrics),
                            warnings=list(run.warnings)),
                "results": [dict(r.__dict__, phase=r.phase.value)
                            for r in cat.repo.score_results(run_id=run_id)]}

    def score_documents(self, payload: Any) -> dict:
        """Stateless: build a throw-away catalog from documents, review, score.

        ``{"schema", "scoring", "metrics", "items", "enrichments",
        "review": "ACCEPTED" | null, "request": {...ScoreRequest...}}``
        """
        if not isinstance(payload, dict):
            raise ValidationError("payload must be a JSON object")
        items = self._cap(documents(payload.get("items"), "items"))
        if not items:
            raise ValidationError("items must be a non-empty list")
        enrichments = documents(payload.get("enrichments"), "enrichments")
        spec = CatalogSpec.from_dict({k: payload.get(k) for k in ("schema", "scoring", "metrics")})
        try:
            schema = CatalogSchema.from_dict(spec.schema)
            profile = ScoringProfile.from_dict(spec.scoring)
        except (KeyError, TypeError, ValueError) as e:
            raise ValidationError(f"invalid catalog spec: {e}") from None
        cat = Catalog("ephemeral", InMemoryCatalogRepository(), schema, profile,
                      _metrics_config(spec.metrics))
        loader = DocumentLoader(cat.repo, schema)
        loader.load_items(items)
        stats = loader.apply_enrichments(enrichments)
        review = payload.get("review", "ACCEPTED")
        if review:
            state = self._state(review)
            for item in cat.repo.items():
                item.review(state)
        req = ScoreRequest.from_dict(payload.get("request"))
        report = self._run(cat, req)
        return {**report_to_dict(report, debug=req.debug), "ingest": stats}

    def score_dimensions(self, payload: Any) -> dict:
        """Stateless: score bare ``(key, value)`` dimension bags, no entity model.

        ``{"pairs": [{"id", "pre": {...}|[...], "post": {...}|[...],
        "category": [...]?, "label"?}], "metrics": {...}?, "request": {...}?}``
        """
        if not isinstance(payload, dict):
            raise ValidationError("payload must be a JSON object")
        rows = self._cap(dimension_pairs(payload.get("pairs")))
        pairs = []
        for i, p in enumerate(rows):
            sid, cat = str(p["id"]), tuple(p.get("category") or ())
            label = str(p.get("label") or sid)
            pre, post = (None if p.get(k) is None else ScoringSubject(
                sid, phase, label=label, category_path=cat,
                dimensions=tuple(dims(p[k], f"pairs[{i}].{k}")))
                for k, phase in (("pre", Phase.PRE), ("post", Phase.POST)))
            pairs.append(SubjectPair(sid, pre, post))
        req = ScoreRequest.from_dict(payload.get("request"))
        engine = ScoringEngine(_metrics_config(payload.get("metrics")), self.registry)
        report = engine.run(StaticSubjectSource(pairs), metrics=req.metrics, phases=req.phases,
                            item_ids=req.item_ids, options=req.options)
        return report_to_dict(report, debug=req.debug)

    # ================================================================== helpers
    def _run(self, cat: Catalog, req: ScoreRequest) -> ScoreReport:
        source = CatalogSubjectSource(cat.repo, profile=cat.profile,
                                    post_policy=CANDIDATE if req.post_view == "CANDIDATE"
                                    else EFFECTIVE)
        engine = ScoringEngine(cat.metrics, self.registry, sinks=[CatalogScoreSink(cat.repo)])
        return engine.run(source, metrics=req.metrics, phases=req.phases,
                          item_ids=req.item_ids, options=req.options)

    def _cap(self, docs: list) -> list:
        if len(docs) > self.max_items:
            raise ValidationError(f"too many records ({len(docs)} > {self.max_items})")
        return docs

    @staticmethod
    def _state(raw: str) -> ReviewState:
        try:
            return ReviewState(str(raw).upper())
        except ValueError:
            raise ValidationError(
                f"review state must be one of {[s.value for s in ReviewState]}") from None
