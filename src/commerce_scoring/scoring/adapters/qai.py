"""QAI — Question Answerability Index, PAIRED. Wraps ``algorithms.qai``.

One synthetic question set is generated per *category* and used for both the
PRE and the POST evidence, so items are grouped by their classification path
(or one fixed ``criteria`` object is used for all items).

Options: ``api``, ``criteria``, ``n_questions``, ``tags``, ``scorer``, ``llm``,
``tau``.
"""
from __future__ import annotations

from collections import OrderedDict
from typing import List

from ..metric import ItemScore, MetricAdapter, MetricContext, MetricKind, Mode
from ..registry import register_metric
from ..subject import Phase, ScoringSubject

DEFAULT_TAGS = ("material", "care", "fit", "use case", "sustainability")


def criteria_for(subject: ScoringSubject, n_questions: int = 12, tags=DEFAULT_TAGS):
    from ...algorithms.qai_questions import QuestionGenerationCriteria
    path = [p.lower() for p in subject.category_path] or ["product"]
    return QuestionGenerationCriteria(
        business_domain=path[0] if len(path) > 1 else "commerce",
        product_category=path[-1],
        product_subcategory=path[1] if len(path) > 2 else "",
        question_context_tags=list(tags), n_questions=n_questions)


@register_metric()
class QAIMetric(MetricAdapter):
    key = "qai"
    label = "Question Answerability Index"
    kind = MetricKind.PAIRED
    scale = 1.0
    required_phases = frozenset({Phase.PRE, Phase.POST})
    supports_self_paired = True

    def compute(self, ctx: MetricContext) -> List[ItemScore]:
        from ...algorithms.qai import QuestionAnswerabilityAPI
        api = self.opt(ctx, "api") or QuestionAnswerabilityAPI()
        fixed = self.opt(ctx, "criteria")
        n_q = int(self.opt(ctx, "n_questions", 12))
        tags = tuple(self.opt(ctx, "tags") or DEFAULT_TAGS)
        kw = dict(scorer=self.opt(ctx, "scorer"), llm=self.opt(ctx, "llm"),
                  tau=float(self.opt(ctx, "tau", 0.6)))

        groups: "OrderedDict[str, list]" = OrderedDict()
        for p in ctx.pairs:
            pre = p.pre if Phase.PRE in ctx.phases else None
            post = p.post if Phase.POST in ctx.phases else None
            if pre is None and post is None:
                continue
            crit = fixed or criteria_for(post or pre, n_q, tags)
            groups.setdefault(crit.key(), [crit, []])[1].append((pre, post))

        out: List[ItemScore] = []
        for crit, rows in groups.values():
            un = [(a or b).payload() for a, b in rows]
            en = [(b or a).payload() for a, b in rows]
            single = {(a or b).subject_id: (Phase.PRE if b is None else Phase.POST)
                      for a, b in rows if a is None or b is None}
            for r in api.score_answerability(un, en, crit, **kw):
                tid = r.enrichmentTargetId
                details = {"criteria": crit.key(), "aqr_pre": r.aqr_pre,
                           "aqr_post": r.aqr_post, "n_questions": r.n_questions,
                           "top_unlocked": [list(t) for t in r.top_unlocked]}
                if tid in single:
                    s = ItemScore(tid, self.key, mode=Mode.SELF_PAIRED, details=details)
                    setattr(s, single[tid].value.lower(), r.qai_post)
                else:
                    s = ItemScore(tid, self.key, pre=r.qai_pre, post=r.qai_post,
                                  mode=Mode.PAIRED, details=details)
                out.append(s)
        return out
