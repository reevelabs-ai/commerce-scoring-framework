"""Per-metric configuration (enable/disable + adapter options), JSON-loadable."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Dict, Iterable, List, Optional

from .aliases import canonical_key, canonical_options


@dataclass
class MetricConfig:
    key: str
    enabled: bool = True
    options: dict = field(default_factory=dict)     # passed to the adapter factory
    label: Optional[str] = None

    def __post_init__(self):
        self.key = canonical_key(self.key)
        self.options = canonical_options(self.options or {})


class MetricsConfigRepository:
    def __init__(self, configs: Iterable[MetricConfig] = ()):
        self._c: Dict[str, MetricConfig] = {c.key: c for c in configs}

    @classmethod
    def default(cls) -> "MetricsConfigRepository":
        return cls(MetricConfig(k) for k in ("rvi", "qai", "pcc", "evg"))

    @classmethod
    def from_dict(cls, doc: dict) -> "MetricsConfigRepository":
        return cls(MetricConfig(key=k, **v) for k, v in doc.get("metrics", {}).items())

    @classmethod
    def from_json(cls, path: str) -> "MetricsConfigRepository":
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))

    def get(self, key: str) -> Optional[MetricConfig]:
        return self._c.get(canonical_key(key))

    def upsert(self, cfg: MetricConfig) -> None:
        self._c[cfg.key] = cfg

    def enabled_keys(self) -> List[str]:
        return [k for k, c in self._c.items() if c.enabled]

    def keys(self) -> List[str]:
        return list(self._c)

    def fingerprint(self) -> str:
        doc = {k: asdict(c) for k, c in sorted(self._c.items())}
        return hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()[:16]
