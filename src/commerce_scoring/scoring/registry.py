"""Metric registry: metric key -> adapter factory. Adding a score = one register call."""
from __future__ import annotations

from typing import Callable, Dict, List, Optional

from .aliases import canonical_key
from .metric import MetricAdapter

Factory = Callable[..., MetricAdapter]


class MetricRegistry:
    def __init__(self):
        self._factories: Dict[str, Factory] = {}

    def register(self, key: str, factory: Factory, *, replace: bool = False) -> None:
        if key in self._factories and not replace:
            raise ValueError(f"metric {key!r} already registered (pass replace=True)")
        self._factories[key] = factory

    def create(self, key: str, **options) -> MetricAdapter:
        return self._factories[canonical_key(key)](**options)

    def __contains__(self, key: str) -> bool:
        return canonical_key(key) in self._factories

    def keys(self) -> List[str]:
        return list(self._factories)


default_registry = MetricRegistry()


def register_metric(key: Optional[str] = None, *, registry: MetricRegistry = default_registry,
                    replace: bool = False):
    """Class decorator: ``@register_metric()`` registers ``cls`` under ``cls.key``."""
    def deco(cls):
        registry.register(key or cls.key, cls, replace=replace)
        return cls
    return deco
