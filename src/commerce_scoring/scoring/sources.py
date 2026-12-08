"""SubjectSource port: where PRE/POST subjects come from."""
from __future__ import annotations

from typing import Iterable, List, Optional, Protocol, Sequence

from .subject import Phase, SubjectPair


class SubjectSource(Protocol):
    def pairs(self, phases: Sequence[Phase],
              item_ids: Optional[Iterable[str]] = None) -> List[SubjectPair]: ...


class StaticSubjectSource:
    """Pre-built pairs (tests, notebooks, other catalogs)."""

    def __init__(self, pairs: Iterable[SubjectPair]):
        self._pairs = list(pairs)

    def pairs(self, phases, item_ids=None) -> List[SubjectPair]:
        ids = set(item_ids) if item_ids is not None else None
        keep = set(phases)
        return [SubjectPair(p.subject_id,
                            p.pre if Phase.PRE in keep else None,
                            p.post if Phase.POST in keep else None)
                for p in self._pairs if ids is None or p.subject_id in ids]

    def describe(self) -> dict:
        return {"source": "static", "pairs": len(self._pairs)}
