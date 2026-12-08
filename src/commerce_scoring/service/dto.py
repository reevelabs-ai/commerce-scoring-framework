"""Request DTOs: validated, JSON-shaped inputs shared by every channel.

Each DTO has ``from_dict`` (validates, raises ``ValidationError``) and
``to_dict``. Channels never pass raw user input to the core.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..model import ReviewState
from ..scoring import Phase
from .errors import ValidationError

_POST_VIEWS = ("EFFECTIVE", "CANDIDATE")


def _require_mapping(doc: Any, what: str) -> dict:
    if doc is None:
        return {}
    if not isinstance(doc, dict):
        raise ValidationError(f"{what} must be a JSON object")
    return doc


def _str_list(raw: Any, what: str) -> Optional[List[str]]:
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = [p for p in (x.strip() for x in raw.split(",")) if p]
    if not isinstance(raw, (list, tuple)) or not all(isinstance(x, str) for x in raw):
        raise ValidationError(f"{what} must be a list of strings")
    return list(raw)


@dataclass
class ScoreRequest:
    """What to score and how.

    ``metrics``     — metric keys (default: every enabled metric);
    ``phases``      — ``["PRE", "POST"]`` (default), or one of them;
    ``post_view``   — ``EFFECTIVE`` (accepted enrichment) or ``CANDIDATE``
                      (proposed + accepted, i.e. before review);
    ``options``     — per-run metric options ``{metric: {...}}``;
    ``item_ids``    — restrict to these items;
    ``debug``       — keep multi-line diagnostic warnings (tracebacks).
    """
    metrics: Optional[List[str]] = None
    phases: Tuple[Phase, ...] = (Phase.PRE, Phase.POST)
    post_view: str = "EFFECTIVE"
    options: Dict[str, dict] = field(default_factory=dict)
    item_ids: Optional[List[str]] = None
    debug: bool = False

    @classmethod
    def from_dict(cls, doc: Any) -> "ScoreRequest":
        doc = _require_mapping(doc, "score request")
        unknown = set(doc) - {"metrics", "phases", "post_view", "options", "item_ids", "debug"}
        if unknown:
            raise ValidationError(f"unknown score request field(s): {sorted(unknown)}")
        try:
            phases = tuple(Phase(p.upper()) for p in
                           (_str_list(doc.get("phases"), "phases") or ["PRE", "POST"]))
        except ValueError:
            raise ValidationError("phases must be PRE and/or POST") from None
        if not phases:
            raise ValidationError("phases must not be empty")
        view = str(doc.get("post_view", "EFFECTIVE")).upper()
        if view not in _POST_VIEWS:
            raise ValidationError(f"post_view must be one of {list(_POST_VIEWS)}")
        options = _require_mapping(doc.get("options"), "options")
        for k, v in options.items():
            _require_mapping(v, f"options.{k}")
        return cls(metrics=_str_list(doc.get("metrics"), "metrics"), phases=phases,
                   post_view=view, options=options,
                   item_ids=_str_list(doc.get("item_ids"), "item_ids"),
                   debug=bool(doc.get("debug", False)))

    def to_dict(self) -> dict:
        return {"metrics": self.metrics, "phases": [p.value for p in self.phases],
                "post_view": self.post_view, "options": self.options,
                "item_ids": self.item_ids, "debug": self.debug}


@dataclass
class ReviewRequest:
    """Move ENRICHED rows to a review state (optionally one activity / some items)."""
    state: ReviewState = ReviewState.ACCEPTED
    activity_id: Optional[str] = None
    item_ids: Optional[List[str]] = None

    @classmethod
    def from_dict(cls, doc: Any) -> "ReviewRequest":
        doc = _require_mapping(doc, "review request")
        try:
            state = ReviewState(str(doc.get("state", "ACCEPTED")).upper())
        except ValueError:
            raise ValidationError(
                f"state must be one of {[s.value for s in ReviewState]}") from None
        return cls(state=state, activity_id=doc.get("activity_id"),
                   item_ids=_str_list(doc.get("item_ids"), "item_ids"))


@dataclass
class CatalogSpec:
    """Create a catalog workspace: schema, scoring profile, metric configuration."""
    catalog_id: Optional[str] = None
    schema: dict = field(default_factory=dict)
    scoring: dict = field(default_factory=dict)
    metrics: Optional[dict] = None

    @classmethod
    def from_dict(cls, doc: Any) -> "CatalogSpec":
        doc = _require_mapping(doc, "catalog spec")
        cid = doc.get("catalog_id")
        if cid is not None and (not isinstance(cid, str) or not cid.strip()
                                or "/" in cid or len(cid) > 128):
            raise ValidationError("catalog_id must be a non-empty string without '/'")
        return cls(catalog_id=cid, schema=_require_mapping(doc.get("schema"), "schema"),
                   scoring=_require_mapping(doc.get("scoring"), "scoring"),
                   metrics=(_require_mapping(doc.get("metrics"), "metrics")
                            if doc.get("metrics") is not None else None))


def documents(raw: Any, what: str) -> List[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(d, dict) for d in raw):
        raise ValidationError(f"{what} must be a list of JSON objects")
    missing = [i for i, d in enumerate(raw) if not d.get("key")]
    if missing:
        raise ValidationError(f"{what}[{missing[0]}] has no 'key'",
                              details={"indexes": missing[:20]})
    return raw


def dimension_pairs(raw: Any) -> List[dict]:
    """Validate ``[{"id", "pre": dims, "post": dims, "category"?: [...]}]``."""
    if not isinstance(raw, list) or not raw:
        raise ValidationError("pairs must be a non-empty list")
    for i, p in enumerate(raw):
        if not isinstance(p, dict) or not p.get("id"):
            raise ValidationError(f"pairs[{i}] needs an 'id'")
        if p.get("pre") is None and p.get("post") is None:
            raise ValidationError(f"pairs[{i}] needs 'pre' and/or 'post' dimensions")
    return raw


def dims(raw: Any, where: str) -> Sequence[Tuple[str, str]]:
    """Dimensions as ``{key: value}`` or ``[{"key"|"dimensionKey", "value"|...}]``."""
    if raw is None:
        return ()
    if isinstance(raw, dict):
        return tuple((str(k), "" if v is None else str(v)) for k, v in raw.items())
    if isinstance(raw, list):
        out = []
        for d in raw:
            if not isinstance(d, dict):
                raise ValidationError(f"{where}: each dimension must be an object")
            k = d.get("key", d.get("dimensionKey"))
            v = d.get("value", d.get("dimensionValue"))
            if not k:
                raise ValidationError(f"{where}: dimension without a key")
            out.append((str(k), "" if v is None else str(v)))
        return tuple(out)
    raise ValidationError(f"{where}: dimensions must be an object or a list")
