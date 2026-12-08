"""Where a ScoreReport goes after a run."""
from __future__ import annotations

import json
from typing import Protocol

from .engine import ScoreReport


class ScoreSink(Protocol):
    def write(self, report: ScoreReport) -> None: ...


class JsonlScoreSink:
    """One JSON line per (item, metric), plus snapshot ids."""

    def __init__(self, path: str):
        self.path = path

    def write(self, report: ScoreReport) -> None:
        with open(self.path, "a", encoding="utf-8") as f:
            for rows in report.scores.values():
                for r in rows:
                    p = report.pairs.get(r.subject_id)
                    d = dict(r.to_dict(), run_id=report.run_id, label=p.label if p else None,
                             pre_snapshot=p.pre.snapshot_id if p and p.pre else None,
                             post_snapshot=p.post.snapshot_id if p and p.post else None)
                    f.write(json.dumps(d, default=str) + "\n")


class CatalogScoreSink:
    """Persist a run as score records in the catalog repository: ScoreMetric, ScoreRun, ScoreResult.

    One ScoreResult per (item, metric, phase); each points at the snapshot it
    was computed from (PREDICTED_POST points at the PRE snapshot it was
    forecast from). Delta and normalised gain are derived (``v_score_lift``), not
    stored.
    """

    def __init__(self, repo):
        self.repo = repo

    def write(self, report: ScoreReport) -> None:
        from ..model import ScoreMetric, ScorePhase, ScoreResult, ScoreRun, new_id

        for key, ad in report.adapters.items():
            self.repo.put_score_metric(ScoreMetric(key, ad.label, ad.kind.value, ad.scale))
        tenant = next((p.pre or p.post for p in report.pairs.values()), None)
        self.repo.put_score_run(ScoreRun(
            run_id=report.run_id, tenant_id=(tenant.meta.get("tenant_id", "") if tenant else ""),
            started_at=report.started_at, finished_at=report.finished_at,
            metrics=tuple(report.scores), pre_policy=report.source_info.get("pre_policy"),
            post_policy=report.source_info.get("post_policy"),
            config_fingerprint=report.config_fingerprint,
            skipped=tuple(sorted(report.skipped.items())),
            warnings=tuple(w for w in report.warnings if "\n" not in w)))

        rows = []
        for key, scores in report.scores.items():
            for s in scores:
                pair = report.pairs.get(s.subject_id)
                pre_snap = pair.pre.snapshot_id if pair and pair.pre else None
                post_snap = pair.post.snapshot_id if pair and pair.post else None
                for phase, value, snap in ((ScorePhase.PRE, s.pre, pre_snap),
                                           (ScorePhase.POST, s.post, post_snap),
                                           (ScorePhase.PREDICTED_POST, s.predicted_post, pre_snap)):
                    if value is None:
                        continue
                    rows.append(ScoreResult(
                        new_id("score", report.run_id, s.subject_id, key, phase.value),
                        report.run_id, s.subject_id, key, phase, float(value), snap, s.mode,
                        (s.details.get(phase.value.lower(), {}) if s.mode == "STATE"
                         else s.details)))
        self.repo.add_score_results(rows)
