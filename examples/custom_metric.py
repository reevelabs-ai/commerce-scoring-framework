"""Add your own score in ~20 lines — then use it from Python, the CLI or REST.

    python examples/custom_metric.py
"""
from commerce_scoring import ScoringService
from commerce_scoring.scoring import MetricContext, ScoringSubject, StateMetric, register_metric


@register_metric()
class AltTextCoverage(StateMetric):
    """Share of a product's images that have alt text (accessibility + image search)."""
    key = "alt"
    label = "Alt-Text Coverage"
    scale = 1.0

    def score_subject(self, subject: ScoringSubject, ctx: MetricContext):
        images = [m for m in subject.media if m.url]
        if not images:
            return 0.0, {"images": 0}
        covered = sum(1 for m in images if (m.alt_text or "").strip())
        return round(covered / len(images), 4), {"images": len(images), "with_alt": covered}


if __name__ == "__main__":
    out = ScoringService().score_documents({
        "items": [{"key": "sku-1", "name": "Desk Lamp",
                   "media": [{"url": "https://img.example.com/lamp/1.jpg", "role": "HERO"},
                             {"url": "https://img.example.com/lamp/2.jpg", "role": "ADDITIONAL"}]}],
        "enrichments": [{"key": "sku-1", "alt_texts": [
            {"image_url": "https://img.example.com/lamp/1.jpg", "role": "HERO",
             "text": "Matte black LED desk lamp with adjustable arm"}]}],
        "request": {"metrics": ["alt", "pcc"]},
    })
    for key, s in out["summary"].items():
        print(f"{key:<4} pre={s['mean_pre']}  post={s['mean_post']}")
