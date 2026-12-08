"""``csf`` command-line channel — a thin adapter over ``ScoringService``.

Examples::

    csf metrics
    csf score --profile profile.json --csv feed.csv --markdown-dir enriched/ --limit 50
    csf score --profile profile.json --items items.json --enrichments enrichments.json
    csf score ... --review none --post-view candidate     # score before review
    csf score-dimensions --input pairs.json --format json
    csf serve --port 8080
    csf gate feed.xml --fail-under 15          # Stage 0, no scoring, no numpy

Exit codes: 0 ok, 2 invalid input, 3 not found, 1 unexpected error,
4 gate failed (products ineligible above the threshold).
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from .. import __version__
from ..ingest import IngestProfile
from ..service import CSFError, NotFoundError, ScoringService


def _read_json(path: str):
    if path == "-":
        return json.load(sys.stdin)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def format_table(report: dict) -> str:
    """Human-readable PRE → POST table from a report dict (any channel's output)."""
    scores = report.get("scores", {})
    keys = list(scores)
    by = {k: {r["subject_id"]: r for r in rows} for k, rows in scores.items()}
    head = f"{'item':<28}" + "".join(f"{k:>24}" for k in keys)
    lines = [head, "-" * len(head)]

    def fmt(x, big):
        return "—" if x is None else (f"{x:.1f}" if big else f"{x:.3f}")

    for sid, label in report.get("items", {}).items():
        cells = []
        for k in keys:
            r = by[k].get(sid)
            if r is None:
                cells.append(f"{'—':>24}")
                continue
            vals = [v for v in (r["pre"], r["post"], r["predicted_post"]) if v is not None]
            big = any(v > 1.0 for v in vals)
            if r["predicted_post"] is not None:
                cell = f"{fmt(r['pre'], big)} → ~{fmt(r['predicted_post'], big)}"
            else:
                cell = f"{fmt(r['pre'], big)} → {fmt(r['post'], big)}"
            cells.append(f"{cell:>24}")
        lines.append(f"{str(label)[:27]:<28}" + "".join(cells))
    return "\n".join(lines)


def format_summary(report: dict) -> str:
    lines = [f"run {report['run_id']}  phases={','.join(report['phases'])}"]
    for k, s in report.get("summary", {}).items():
        extra = (f"  predicted_post={s['mean_predicted_post']}"
                 if s.get("mean_predicted_post") is not None else "")
        lines.append(f"  {k:<5} n={s['n']:<5} pre={s['mean_pre']}  post={s['mean_post']}  "
                     f"Δ={s['mean_delta']}  improved={s['share_improved']}{extra}  "
                     f"modes={s['modes']}")
    if report.get("skipped"):
        lines.append(f"skipped: {report['skipped']}")
    for w in report.get("warnings", []):
        lines.append(f"warning: {w}")
    return "\n".join(lines)


def _emit(report: dict, fmt: str, out: Optional[str]) -> None:
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, default=str)
        print(f"wrote {out}", file=sys.stderr)
    if fmt == "json":
        print(json.dumps(report, indent=2, default=str))
        return
    if fmt == "table":
        print(format_table(report) + "\n")
    print(format_summary(report))


def _score_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--metrics", help="comma-separated metric keys (default: all enabled)")
    p.add_argument("--phases", default="PRE,POST", help="PRE,POST | PRE | POST")
    p.add_argument("--metrics-config", help='JSON file: {"rvi": {"options": {...}}, ...}')
    p.add_argument("--format", choices=("table", "summary", "json"), default="table")
    p.add_argument("--out", help="also write the full JSON report to this file")
    p.add_argument("--debug", action="store_true", help="keep diagnostic tracebacks")


def _request(args) -> dict:
    return {"metrics": args.metrics, "phases": args.phases,
            "post_view": getattr(args, "post_view", "effective").upper(), "debug": args.debug}


def cmd_metrics(svc: ScoringService, args) -> int:
    metrics = svc.list_metrics()
    if args.format == "json":
        print(json.dumps(metrics, indent=2))
        return 0
    for m in metrics:
        print(f"{m['key']:<6} {m.get('kind', ''):<11} {m.get('label', '')}")
    return 0


def cmd_score(svc: ScoringService, args) -> int:
    doc = _read_json(args.profile) if args.profile else {}
    if args.metrics_config:
        doc["metrics"] = _read_json(args.metrics_config)
    cat = svc.create_catalog({k: doc.get(k) for k in ("schema", "scoring", "metrics")})
    cid = cat["catalog_id"]
    if args.csv or args.markdown_dir:
        stats = svc.load_files(cid, IngestProfile.from_dict(doc), csv_path=args.csv,
                               markdown_dir=args.markdown_dir, limit=args.limit,
                               require_enriched=args.require_enriched)
    else:
        stats = {}
    if args.items:
        stats["items"] = svc.add_items(cid, _read_json(args.items)[: args.limit])["created"]
    if args.enrichments:
        stats.update(svc.add_enrichments(cid, _read_json(args.enrichments)))
    if args.review != "none":
        svc.review(cid, {"state": "ACCEPTED" if args.review == "accept" else "REJECTED"})
    desc = svc.describe_catalog(cid)
    print(f"loaded {desc['items']} items {stats}; enrichment states "
          f"{desc['enrichment_states']}", file=sys.stderr)
    _emit(svc.score_catalog(cid, _request(args)), args.format, args.out)
    return 0


def cmd_score_dimensions(svc: ScoringService, args) -> int:
    payload = _read_json(args.input)
    if args.metrics_config:
        payload["metrics"] = _read_json(args.metrics_config)
    payload["request"] = {**_request(args), **(payload.get("request") or {})}
    payload["request"].pop("post_view", None)
    _emit(svc.score_dimensions(payload), args.format, args.out)
    return 0


def cmd_serve(svc: ScoringService, args) -> int:
    from .rest import serve
    serve(host=args.host, port=args.port, service=svc)
    return 0


def format_gate(summary: dict, show: int = 20) -> str:
    """Human-readable Stage 0 report. Pass/fail and reasons, never a score."""
    total, bad = summary["total"], summary["ineligible"]
    lines = [
        "",
        "  Stage 0 eligibility gate",
        "",
        f"  Products checked   {total}",
        f"  Eligible           {summary['eligible']}  ({summary['eligible_share'] * 100:.1f}%)",
        f"  Ineligible         {bad}",
        "",
    ]
    if summary["findings_by_code"]:
        lines.append("  Failures by rule")
        width = max(len(c) for c in summary["findings_by_code"])
        for code, n in summary["findings_by_code"].items():
            lines.append(f"    {code.ljust(width)}   {n}")
        lines.append("")
    failed = [p for p in summary["products"] if not p["eligible"]]
    if failed:
        shown = failed[:show]
        lines.append(f"  Ineligible products (showing {len(shown)} of {len(failed)})")
        for prod in shown:
            lines.append(f"    {prod['id']}")
            for f in prod["findings"]:
                lines.append(f"      - {f['code']}: {f['message']}")
        lines.append("")
    if bad:
        lines.append(f"  {bad} of {total} products cannot serve in free listings or ads.")
    else:
        lines.append("  All products pass the eligibility gate.")
    lines.append("")
    return "\n".join(lines)


def cmd_gate(_svc, args) -> int:
    """Stage 0 pre-filter. Imports no scoring code, so it needs neither numpy nor scipy."""
    from ..eligibility import evaluate_all, read

    products = read(args.feed)
    if not products:
        print(f"error: no products found in {args.feed}", file=sys.stderr)
        return 2

    summary = evaluate_all(products, require_gtin=args.require_gtin)
    pct = (1 - summary["eligible_share"]) * 100
    failed = summary["ineligible"] > 0 if args.fail_under is None else pct > args.fail_under
    summary["threshold_pct"] = args.fail_under
    summary["ineligible_pct"] = round(pct, 2)
    summary["passed"] = not failed

    if args.format == "json":
        print(json.dumps(summary, indent=2))
    elif args.quiet:
        suffix = "" if args.fail_under is None else f", threshold {args.fail_under:g}%"
        print(f"{'FAIL' if failed else 'PASS'}  {summary['ineligible']}/{summary['total']}"
              f" ineligible ({pct:.1f}%{suffix})")
    else:
        print(format_gate(summary, args.show))
        if args.fail_under is not None:
            state = "Above" if failed else "Within"
            print(f"  {state} the {args.fail_under:g}% threshold ({pct:.1f}%).\n")
    return 4 if failed else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="csf", description="Commerce Scoring Framework")
    ap.add_argument("--version", action="version", version=f"csf {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("metrics", help="list registered metrics")
    p.add_argument("--format", choices=("table", "json"), default="table")
    p.set_defaults(func=cmd_metrics)

    p = sub.add_parser("score", help="ingest a catalog (+ enrichment) and score PRE vs POST")
    p.add_argument("--profile", help="ingest profile JSON (schema, mappings, scoring, metrics)")
    p.add_argument("--csv", help="source feed CSV (needs a 'tabular' mapping in the profile)")
    p.add_argument("--markdown-dir", help="directory of enriched markdown files")
    p.add_argument("--items", help="item documents JSON (list)")
    p.add_argument("--enrichments", help="enrichment documents JSON (list)")
    p.add_argument("--limit", type=int)
    p.add_argument("--require-enriched", action="store_true",
                   help="only load feed items that have an enrichment file")
    p.add_argument("--review", choices=("accept", "reject", "none"), default="accept",
                   help="review applied to the enrichment before scoring (default accept)")
    p.add_argument("--post-view", choices=("effective", "candidate"), default="effective")
    _score_args(p)
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("score-dimensions", help="score bare PRE/POST dimension bags")
    p.add_argument("--input", required=True, help='JSON {"pairs": [...]} or "-" for stdin')
    _score_args(p)
    p.set_defaults(func=cmd_score_dimensions)

    p = sub.add_parser(
        "gate",
        help="Stage 0: check a feed against the hard eligibility rules (no scoring)")
    p.add_argument("feed", help="RSS/XML, TSV or CSV product feed")
    p.add_argument("--require-gtin", action="store_true",
                   help="treat a missing gtin as a failure (it is conditionally required)")
    p.add_argument("--fail-under", type=float, metavar="PCT",
                   help="only fail above PCT%% ineligible, so an imperfect catalog "
                        "can adopt the gate in CI and ratchet the threshold down")
    p.add_argument("--show", type=int, default=20,
                   help="how many ineligible products to list (default 20)")
    p.add_argument("--quiet", action="store_true", help="one-line verdict, for CI logs")
    p.add_argument("--format", choices=("table", "json"), default="table")
    p.set_defaults(func=cmd_gate, needs_service=False)

    p = sub.add_parser("serve", help="run the REST API (stdlib WSGI server)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)
    p.set_defaults(func=cmd_serve)
    return ap


def main(argv: Optional[List[str]] = None, service: Optional[ScoringService] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "needs_service", True):
            service = service or ScoringService()
        return args.func(service, args)
    except NotFoundError as e:
        print(f"error: {e.message}", file=sys.stderr)
        return 3
    except CSFError as e:
        print(f"error: {e.message}", file=sys.stderr)
        return 2
    except (OSError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
