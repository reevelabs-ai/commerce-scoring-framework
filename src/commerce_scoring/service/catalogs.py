"""Catalog workspaces and the store port that holds them.

A ``Catalog`` bundles a repository with the schema, scoring profile and metric
configuration it was created with. ``CatalogStore`` is a port: the in-memory
store suits tests, the CLI and single-process servers; a database-backed store
only has to implement the same five methods and hand out repositories that
satisfy ``model.CatalogRepository``.
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Protocol

from ..ingest import CatalogSchema
from ..model import CatalogRepository, InMemoryCatalogRepository
from ..scoring import MetricsConfigRepository, ScoringProfile
from .errors import ConflictError, NotFoundError


@dataclass
class Catalog:
    catalog_id: str
    repo: CatalogRepository
    schema: CatalogSchema
    profile: ScoringProfile = field(default_factory=ScoringProfile)
    metrics: MetricsConfigRepository = field(default_factory=MetricsConfigRepository.default)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)


class CatalogStore(Protocol):
    def create(self, catalog_id: Optional[str], schema: CatalogSchema,
               profile: ScoringProfile, metrics: MetricsConfigRepository) -> Catalog: ...
    def get(self, catalog_id: str) -> Catalog: ...
    def list(self) -> List[str]: ...
    def delete(self, catalog_id: str) -> None: ...


RepositoryFactory = Callable[[str], CatalogRepository]


class InMemoryCatalogStore:
    def __init__(self, repository_factory: RepositoryFactory = lambda _cid:
                 InMemoryCatalogRepository(), *, max_catalogs: int = 1000):
        self._factory = repository_factory
        self._catalogs: Dict[str, Catalog] = {}
        self._lock = threading.Lock()
        self.max_catalogs = max_catalogs

    def create(self, catalog_id, schema, profile, metrics) -> Catalog:
        cid = catalog_id or uuid.uuid4().hex[:12]
        with self._lock:
            if cid in self._catalogs:
                raise ConflictError(f"catalog {cid!r} already exists")
            if len(self._catalogs) >= self.max_catalogs:
                raise ConflictError("catalog limit reached; delete a catalog first")
            cat = Catalog(cid, self._factory(cid), schema, profile, metrics)
            schema.register(cat.repo.dictionary)
            self._catalogs[cid] = cat
            return cat

    def get(self, catalog_id: str) -> Catalog:
        cat = self._catalogs.get(catalog_id)
        if cat is None:
            raise NotFoundError(f"catalog {catalog_id!r} not found")
        return cat

    def list(self) -> List[str]:
        return sorted(self._catalogs)

    def delete(self, catalog_id: str) -> None:
        with self._lock:
            if self._catalogs.pop(catalog_id, None) is None:
                raise NotFoundError(f"catalog {catalog_id!r} not found")
