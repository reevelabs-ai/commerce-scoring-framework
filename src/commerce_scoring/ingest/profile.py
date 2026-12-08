"""Ingest profile: one JSON file that onboards a catalog without writing code.

::

    {"schema":   {...CatalogSchema...},
     "tabular":  {...TabularMapping...},        # how to read the source feed
     "markdown": {...MarkdownMapping...},       # how to read enriched markdown
     "scoring":  {...ScoringProfile...},        # how entities map onto scores
     "metrics":  {"rvi": {"options": {...}}, ...}}

Every section is optional except ``tabular`` when a CSV feed is loaded.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Optional

from ..model import CatalogRepository, ReviewState
from .documents import DocumentLoader
from .markdown import MarkdownMapping
from .schema import CatalogSchema
from .tabular import TabularMapping


@dataclass
class IngestProfile:
    schema: CatalogSchema = field(default_factory=CatalogSchema)
    tabular: Optional[TabularMapping] = None
    markdown: MarkdownMapping = field(default_factory=MarkdownMapping)
    scoring: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, doc: dict) -> "IngestProfile":
        return cls(schema=CatalogSchema.from_dict(doc.get("schema")),
                   tabular=(TabularMapping.from_dict(doc["tabular"])
                            if doc.get("tabular") else None),
                   markdown=MarkdownMapping.from_dict(doc.get("markdown")),
                   scoring=dict(doc.get("scoring") or {}),
                   metrics=dict(doc.get("metrics") or {}))

    @classmethod
    def from_json(cls, path: str) -> "IngestProfile":
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


def load_catalog_files(repo: CatalogRepository, profile: IngestProfile, *,
                       csv_path: Optional[str] = None, markdown_dir: Optional[str] = None,
                       limit: Optional[int] = None, require_enriched: bool = False,
                       review_state: ReviewState = ReviewState.PROPOSED,
                       batch_label: str = "enrichment") -> dict:
    """Load a CSV feed (SOURCE) and a directory of enriched markdown (ENRICHED).

    With ``require_enriched`` only feed items that have an enrichment file are
    loaded (handy for before/after studies on a sample).
    """
    loader = DocumentLoader(repo, profile.schema)
    idx = profile.markdown.index(markdown_dir) if markdown_dir else {}
    ids = []
    if csv_path:
        if profile.tabular is None:
            raise ValueError("profile has no 'tabular' mapping for the CSV feed")
        keys = list(idx) if (require_enriched and idx) else None
        docs = profile.tabular.read_csv(csv_path, keys=keys, limit=limit)
        ids = loader.load_items(docs, source_format="CSV",
                                batch_id=os.path.basename(csv_path))
    item_keys = [repo.get_item(i).header.external_key for i in ids] if ids else list(idx)
    paths = [idx[k] for k in item_keys if k in idx]
    stats = loader.apply_enrichments(profile.markdown.documents(paths),
                                     review_state=review_state, batch_label=batch_label)
    return {"items": len(ids), **stats}
