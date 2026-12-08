"""Metric adapter contract.

Three kinds of metric, because "score before and after enrichment" means
different things for different scores:

* ``STATE``      — a function of one view. Scored independently on PRE and on
                   POST (PCC).
* ``PAIRED``     — needs both views at once (RVI freezes its dimension universe
                   from PRE ∪ POST; QAI uses one question set for both). With a
                   single phase it runs **self-paired** (that view on both
                   sides); the result is flagged ``mode="SELF_PAIRED"`` and is
                   *not* numerically comparable with a paired score.
* ``PREDICTIVE`` — reads PRE only and forecasts POST (EVG). When an observed
                   POST exists, the forecast is back-tested against it.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from .aliases import canonical_options
from .subject import Phase, ScoringSubject, SubjectPair


class MetricKind(str, Enum):
    STATE = "STATE"
    PAIRED = "PAIRED"
    PREDICTIVE = "PREDICTIVE"


class Mode:
    PAIRED = "PAIRED"
    SELF_PAIRED = "SELF_PAIRED"
    STATE = "STATE"
    PREDICTIVE = "PREDICTIVE"


@dataclass
class ItemScore:
    subject_id: str
    metric_key: str
    pre: Optional[float] = None
    post: Optional[float] = None
    predicted_post: Optional[float] = None
    mode: str = ""
    scale: float = 1.0
    details: dict = field(default_factory=dict)

    @property
    def delta(self) -> Optional[float]:
        if self.pre is None or self.post is None:
            return None
        return self.post - self.pre

    @property
    def gain(self) -> Optional[float]:
        """Normalised gain (post − pre) / (scale − pre): the share of the headroom realised.

        This is Hake's normalised gain *g* (Hake 1998), written η in the docs.
        """
        if self.delta is None or self.scale - self.pre <= 1e-12:
            return None
        return self.delta / (self.scale - self.pre)

    @property
    def eta(self) -> Optional[float]:
        """Deprecated alias of :attr:`gain`, kept for one minor version."""
        return self.gain

    def to_dict(self) -> dict:
        def r(x):
            return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(x, 6)
        return {"subject_id": self.subject_id, "metric": self.metric_key, "mode": self.mode,
                "pre": r(self.pre), "post": r(self.post), "delta": r(self.delta),
                "gain": r(self.gain), "eta": r(self.gain),       # eta: deprecated alias
                "predicted_post": r(self.predicted_post),
                "details": self.details}


@dataclass
class MetricContext:
    pairs: Sequence[SubjectPair]
    phases: FrozenSet[Phase]
    options: Mapping[str, object] = field(default_factory=dict)
    upstream: Dict[str, Dict[str, ItemScore]] = field(default_factory=dict)  # key -> id -> score
    warnings: List[str] = field(default_factory=list)

    def subjects(self, phase: Phase) -> List[ScoringSubject]:
        if phase not in self.phases:
            return []
        return [s for s in (p.get(phase) for p in self.pairs) if s is not None]

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


class MetricAdapter(ABC):
    """Implement ``compute``; declare ``key``, ``label``, ``kind``, ``scale``.

    ``required_phases`` — phases without which the metric cannot run at all.
    ``uses`` — soft dependencies: metrics that, if also selected, run first and
    are exposed in ``ctx.upstream``. A missing soft dependency is not an error.
    """
    key: str = ""
    label: str = ""
    kind: MetricKind = MetricKind.STATE
    scale: float = 1.0
    required_phases: FrozenSet[Phase] = frozenset()
    uses: Tuple[str, ...] = ()
    supports_self_paired: bool = False

    def __init__(self, **options):
        self.options = canonical_options(options)

    def opt(self, ctx: MetricContext, name: str, default=None):
        return ctx.options.get(name, self.options.get(name, default))

    @abstractmethod
    def compute(self, ctx: MetricContext) -> List[ItemScore]:
        ...


class StateMetric(MetricAdapter):
    """Convenience base: implement ``score_subject`` and get PRE/POST for free."""
    kind = MetricKind.STATE

    @abstractmethod
    def score_subject(self, subject: ScoringSubject, ctx: MetricContext) -> Tuple[float, dict]:
        ...

    def compute(self, ctx: MetricContext) -> List[ItemScore]:
        out = []
        for p in ctx.pairs:
            s = ItemScore(p.subject_id, self.key, mode=Mode.STATE, scale=self.scale)
            for phase in (Phase.PRE, Phase.POST):
                subj = p.get(phase) if phase in ctx.phases else None
                if subj is None:
                    continue
                value, details = self.score_subject(subj, ctx)
                setattr(s, phase.value.lower(), value)
                s.details[phase.value.lower()] = details
            if s.pre is not None or s.post is not None:
                out.append(s)
        return out
