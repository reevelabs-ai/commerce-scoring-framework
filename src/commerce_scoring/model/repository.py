"""Repository port for the catalog entity model, plus an in-memory implementation.

The Protocol is what a Postgres implementation would satisfy;
``InMemoryCatalogRepository`` backs tests, the CLI/REST channels and notebooks.
"""
from __future__ import annotations

import json
from typing import Dict, Iterable, Iterator, List, Optional, Protocol

from .dictionary import AttributeDictionary
from .item import CatalogItem
from .provenance import EnrichmentActivity, IngestionRecord, Provenance
from .scores import ScoreMetric, ScoreResult, ScoreRun
from .views import EnrichmentSnapshot


class CatalogRepository(Protocol):
    dictionary: AttributeDictionary

    def put_item(self, item: CatalogItem) -> None: ...
    def get_item(self, item_id: str) -> Optional[CatalogItem]: ...
    def find_by_external_key(self, external_key: str) -> Optional[CatalogItem]: ...
    def items(self, item_ids: Optional[Iterable[str]] = None) -> Iterator[CatalogItem]: ...

    def put_ingestion(self, rec: IngestionRecord) -> None: ...
    def put_activity(self, act: EnrichmentActivity) -> None: ...
    def get_activity(self, activity_id: str) -> Optional[EnrichmentActivity]: ...
    def put_provenance(self, prov: Provenance) -> None: ...
    def get_provenance(self, provenance_id: str) -> Optional[Provenance]: ...

    def put_snapshot(self, snap: EnrichmentSnapshot) -> None: ...
    def get_snapshot(self, snapshot_id: str) -> Optional[EnrichmentSnapshot]: ...
    def snapshots_for(self, item_id: str) -> List[EnrichmentSnapshot]: ...

    def put_score_metric(self, metric: ScoreMetric) -> None: ...
    def put_score_run(self, run: ScoreRun) -> None: ...
    def add_score_results(self, results: Iterable[ScoreResult]) -> None: ...
    def score_results(self, *, run_id: Optional[str] = None,
                      item_id: Optional[str] = None) -> List[ScoreResult]: ...


class InMemoryCatalogRepository:
    def __init__(self, dictionary: Optional[AttributeDictionary] = None):
        self.dictionary = dictionary or AttributeDictionary()
        self._items: Dict[str, CatalogItem] = {}
        self._by_key: Dict[str, str] = {}
        self.ingestions: Dict[str, IngestionRecord] = {}
        self.activities: Dict[str, EnrichmentActivity] = {}
        self.provenance: Dict[str, Provenance] = {}
        self.snapshots: Dict[str, EnrichmentSnapshot] = {}
        self.metrics: Dict[str, ScoreMetric] = {}
        self.runs: Dict[str, ScoreRun] = {}
        self.results: List[ScoreResult] = []

    # items
    def put_item(self, item: CatalogItem) -> None:
        self._items[item.item_id] = item
        if item.header.external_key:
            self._by_key[item.header.external_key] = item.item_id

    def get_item(self, item_id: str) -> Optional[CatalogItem]:
        return self._items.get(item_id)

    def find_by_external_key(self, external_key: str) -> Optional[CatalogItem]:
        iid = self._by_key.get(external_key)
        return self._items.get(iid) if iid else None

    def items(self, item_ids: Optional[Iterable[str]] = None) -> Iterator[CatalogItem]:
        if item_ids is None:
            yield from self._items.values()
        else:
            for iid in item_ids:
                if iid in self._items:
                    yield self._items[iid]

    def __len__(self) -> int:
        return len(self._items)

    # lineage
    def put_ingestion(self, rec: IngestionRecord) -> None:
        self.ingestions[rec.ingestion_id] = rec

    def put_activity(self, act: EnrichmentActivity) -> None:
        self.activities[act.activity_id] = act

    def get_activity(self, activity_id: str) -> Optional[EnrichmentActivity]:
        return self.activities.get(activity_id)

    def put_provenance(self, prov: Provenance) -> None:
        self.provenance[prov.provenance_id] = prov

    def get_provenance(self, provenance_id: str) -> Optional[Provenance]:
        return self.provenance.get(provenance_id)

    # snapshots
    def put_snapshot(self, snap: EnrichmentSnapshot) -> None:
        self.snapshots[snap.snapshot_id] = snap

    def get_snapshot(self, snapshot_id: str) -> Optional[EnrichmentSnapshot]:
        return self.snapshots.get(snapshot_id)

    def snapshots_for(self, item_id: str) -> List[EnrichmentSnapshot]:
        return sorted((s for s in self.snapshots.values() if s.item_id == item_id),
                      key=lambda s: (s.taken_at, s.phase.value))

    # scores
    def put_score_metric(self, metric: ScoreMetric) -> None:
        self.metrics[metric.metric_key] = metric

    def put_score_run(self, run: ScoreRun) -> None:
        self.runs[run.run_id] = run

    def add_score_results(self, results: Iterable[ScoreResult]) -> None:
        self.results.extend(results)

    def score_results(self, *, run_id: Optional[str] = None,
                      item_id: Optional[str] = None) -> List[ScoreResult]:
        return [r for r in self.results
                if (run_id is None or r.run_id == run_id)
                and (item_id is None or r.item_id == item_id)]

    # export
    def export_scores_json(self, path: str) -> None:
        """Dump runs, snapshots (metadata) and results — the score tables."""
        doc = {
            "score_metric": [m.__dict__ for m in self.metrics.values()],
            "score_run": [dict(r.__dict__, skipped=[list(s) for s in r.skipped],
                               metrics=list(r.metrics), warnings=list(r.warnings))
                          for r in self.runs.values()],
            "enrichment_snapshot": [s.to_dict() for s in self.snapshots.values()],
            "score_result": [dict(r.__dict__, phase=r.phase.value) for r in self.results],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=1, default=str)
