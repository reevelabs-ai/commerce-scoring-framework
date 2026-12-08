"""ScoringEngine — runs configured metrics over PRE/POST subjects.

A metric runs when it is enabled in the configuration, or when it is
requested explicitly and registered (then with default options).

Warn-don't-raise: a metric that cannot run is *skipped* with a
reason (``unconfigured``, ``disabled``, ``no_adapter``, ``adapter_build_failed``,
``missing_pre``, ``missing_post``, ``no_subjects``, ``compute_error``) and the
rest of the run continues. Metrics run in dependency order (``uses``), so EVG
sees the RVI scores of the same run.
"""
from __future__ import annotations

import datetime as _dt
import statistics
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Union

from .aliases import canonical_key, canonical_keys, canonical_options
from .config import MetricConfig, MetricsConfigRepository
from .metric import ItemScore, MetricAdapter, MetricContext, MetricKind
from .registry import MetricRegistry, default_registry
from .sources import SubjectSource
from .subject import Phase, SubjectPair


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


@dataclass
class ScoreReport:
    run_id: str
    started_at: str
    finished_at: str = ""
    phases: tuple = ()
    adapters: Dict[str, MetricAdapter] = field(default_factory=dict)
    scores: Dict[str, List[ItemScore]] = field(default_factory=dict)
    skipped: Dict[str, str] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    pairs: Dict[str, SubjectPair] = field(default_factory=dict)
    config_fingerprint: str = ""
    source_info: dict = field(default_factory=dict)

    def score(self, metric: str, subject_id: str) -> Optional[ItemScore]:
        for s in self.scores.get(metric, ()):
            if s.subject_id == subject_id:
                return s
        return None

    def summary(self) -> Dict[str, dict]:
        out = {}
        for key, rows in self.scores.items():
            def mean(xs):
                xs = [x for x in xs if x is not None]
                return round(statistics.fmean(xs), 4) if xs else None
            deltas = [r.delta for r in rows if r.delta is not None]
            out[key] = {
                "n": len(rows),
                "modes": sorted({r.mode for r in rows}),
                "mean_pre": mean(r.pre for r in rows),
                "mean_post": mean(r.post for r in rows),
                "mean_delta": mean(deltas),
                "mean_gain": mean(r.gain for r in rows),
                "share_improved": (round(sum(d > 0 for d in deltas) / len(deltas), 4)
                                   if deltas else None),
                "mean_predicted_post": mean(r.predicted_post for r in rows),
            }
        return out

    def to_dict(self) -> dict:
        return {"run_id": self.run_id, "started_at": self.started_at,
                "finished_at": self.finished_at, "phases": [p.value for p in self.phases],
                "config_fingerprint": self.config_fingerprint, "source": self.source_info,
                "skipped": self.skipped, "warnings": self.warnings, "summary": self.summary(),
                "scores": {k: [r.to_dict() for r in v] for k, v in self.scores.items()}}

    def format_table(self) -> str:
        keys = list(self.scores)
        head = f"{'item':<28}" + "".join(f"{k:>26}" for k in keys)
        lines = [head, "-" * len(head)]
        for sid, pair in self.pairs.items():
            cells = []
            for k in keys:
                s = self.score(k, sid)
                if s is None:
                    cells.append(f"{'—':>26}")
                    continue
                big = s.scale > 1

                def fmt(x, big=big):
                    return "—" if x is None else (f"{x:.1f}" if big else f"{x:.3f}")
                if s.predicted_post is not None:
                    cell = f"{fmt(s.pre)} → ~{fmt(s.predicted_post)}"
                else:
                    cell = f"{fmt(s.pre)} → {fmt(s.post)}"
                cells.append(f"{cell:>26}")
            lines.append(f"{pair.label[:27]:<28}" + "".join(cells))
        return "\n".join(lines)


class ScoringEngine:
    def __init__(self, config: Optional[MetricsConfigRepository] = None,
                 registry: MetricRegistry = default_registry, sinks: Sequence = ()):
        self.config = config or MetricsConfigRepository.default()
        self.registry = registry
        self.sinks = list(sinks)

    def run(self, source: Union[SubjectSource, Iterable[SubjectPair]], *,
            metrics: Optional[Sequence[str]] = None,
            phases: Iterable[Phase] = (Phase.PRE, Phase.POST),
            item_ids: Optional[Iterable[str]] = None,
            options: Optional[Dict[str, dict]] = None) -> ScoreReport:
        phases = tuple(sorted(set(phases), key=lambda p: p.value != "PRE"))
        report = ScoreReport(run_id=str(uuid.uuid4()), started_at=_now(), phases=phases,
                             config_fingerprint=self.config.fingerprint())
        pairs = (source.pairs(phases, item_ids) if hasattr(source, "pairs")
                 else list(source))
        report.pairs = {p.subject_id: p for p in pairs}
        report.source_info = getattr(source, "describe", lambda: {})()

        if metrics is not None:
            metrics = canonical_keys(metrics)
        adapters = self._build(metrics, report)
        options = {canonical_key(k): canonical_options(v or {})
                   for k, v in (options or {}).items()}
        upstream: Dict[str, Dict[str, ItemScore]] = {}
        for key in self._order(adapters):
            ad = adapters[key]
            avail = frozenset(ph for ph in phases if any(p.get(ph) for p in pairs))
            if not pairs:
                report.skipped[key] = "no_subjects"
                continue
            missing = ad.required_phases - avail
            if missing and not (ad.kind is MetricKind.PAIRED and ad.supports_self_paired
                                and avail):
                report.skipped[key] = "missing_" + sorted(missing)[0].value.lower()
                continue
            ctx = MetricContext(pairs, avail, options.get(key, {}),
                                {k: v for k, v in upstream.items() if k in ad.uses})
            try:
                rows = ad.compute(ctx)
            except Exception as e:  # warn-don't-raise
                report.skipped[key] = "compute_error"
                report.warnings.append(f"{key}: {type(e).__name__}: {e}")
                report.warnings.append(traceback.format_exc(limit=3))
                continue
            report.warnings.extend(f"{key}: {w}" for w in ctx.warnings)
            report.scores[key] = rows
            report.adapters[key] = ad
            upstream[key] = {r.subject_id: r for r in rows}

        report.finished_at = _now()
        for sink in self.sinks:
            try:
                sink.write(report)
            except Exception as e:
                report.warnings.append(f"sink {type(sink).__name__}: {e}")
        return report

    # ------------------------------------------------------------------ helpers
    def _build(self, metrics, report) -> Dict[str, MetricAdapter]:
        keys = list(metrics) if metrics is not None else self.config.enabled_keys()
        out: Dict[str, MetricAdapter] = {}
        for key in keys:
            cfg = self.config.get(key)
            if cfg is None and metrics is not None and key in self.registry:
                cfg = MetricConfig(key)     # explicitly requested: run with default options
            if cfg is None:
                report.skipped[key] = "unconfigured"
            elif not cfg.enabled:
                report.skipped[key] = "disabled"
            elif key not in self.registry:
                report.skipped[key] = "no_adapter"
            else:
                try:
                    out[key] = self.registry.create(key, **cfg.options)
                except Exception as e:
                    report.skipped[key] = "adapter_build_failed"
                    report.warnings.append(f"{key}: {type(e).__name__}: {e}")
        return out

    @staticmethod
    def _order(adapters: Dict[str, MetricAdapter]) -> List[str]:
        done: List[str] = []
        visiting: set = set()

        def visit(k):
            if k in done or k not in adapters:
                return
            if k in visiting:
                raise ValueError(f"metric dependency cycle at {k!r}")
            visiting.add(k)
            for dep in adapters[k].uses:
                visit(dep)
            visiting.discard(k)
            done.append(k)

        for k in adapters:
            visit(k)
        return done
