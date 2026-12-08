"""Quickstart: load a catalog, apply enrichment, review it, score PRE vs POST.

    pip install -e ".[rvi]"
    python examples/quickstart.py
"""
import json
import os

from commerce_scoring import IngestProfile, ScoringService

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> None:
    with open(os.path.join(HERE, "profile.json"), encoding="utf-8") as f:
        profile_doc = json.load(f)

    svc = ScoringService()
    catalog = svc.create_catalog({"catalog_id": "demo",
                                  **{k: profile_doc[k] for k in ("schema", "scoring", "metrics")}})

    # 1) SOURCE layer from a CSV feed, ENRICHED layer (PROPOSED) from markdown files.
    stats = svc.load_files("demo", IngestProfile.from_dict(profile_doc),
                           csv_path=os.path.join(HERE, "catalog.csv"),
                           markdown_dir=os.path.join(HERE, "enriched"))
    print("ingest:", stats)

    # 2) More items + enrichment as JSON documents (what a REST client would send).
    with open(os.path.join(HERE, "items.json"), encoding="utf-8") as f:
        svc.add_items("demo", json.load(f))
    with open(os.path.join(HERE, "enrichments.json"), encoding="utf-8") as f:
        svc.add_enrichments("demo", json.load(f))

    # 3) Score the candidate enrichment before anyone has reviewed it...
    preview = svc.score_catalog("demo", {"post_view": "CANDIDATE"})
    # 4) ...then accept it and score what shoppers will actually see.
    svc.review("demo", {"state": "ACCEPTED"})
    report = svc.score_catalog("demo")

    print(f"catalog {catalog['catalog_id']}: {svc.describe_catalog('demo')['items']} items")
    for key, s in report["summary"].items():
        print(f"  {key.upper():<4} pre={s['mean_pre']}  post={s['mean_post']}  "
              f"delta={s['mean_delta']}  (candidate preview post={preview['summary'][key]['mean_post']})")


if __name__ == "__main__":
    main()
