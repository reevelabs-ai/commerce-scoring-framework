<div align="center">

# Commerce Scoring Framework

**Measure what product-content enrichment is actually worth.**

Score every product page for retrieval visibility, answerability, persuasion and
expected visibility gain, **before and after** enrichment, from one engine that you
can call from Python, the command line or a REST API.

[![CI](https://github.com/reevelabs-ai/commerce-scoring-framework/actions/workflows/ci.yml/badge.svg)](https://github.com/reevelabs-ai/commerce-scoring-framework/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.9%20%7C%203.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue)](pyproject.toml)
[![License](https://img.shields.io/badge/license-Apache--2.0-green)](LICENSE)
[![Typed](https://img.shields.io/badge/typing-typed-informational)](src/commerce_scoring/py.typed)

[Overview](docs/overview.md) · [Quick start](#quick-start) · [Stage 0 gate](#stage-0-can-the-product-be-served-at-all) · [The scores](#four-scores-one-engine) · [Architecture](#architecture) · [Extending](#extend-it) · [Docs](docs/)

</div>

---

Retailers spend heavily on rewriting titles, filling attributes, writing FAQs
and generating alt-text, increasingly with LLMs. Most teams cannot answer the
questions that follow:

* *Did the new content make products easier to find, in search and in AI assistants?*
* *Which products should we enrich first?*
* *Is this batch of proposed LLM content good enough to accept?*

**The Commerce Scoring Framework (CSF) makes those questions measurable.** It
keeps the original feed and the enrichment as separate, reviewable **layers**,
scores both views with four complementary metrics, and traces every number
back to the exact data it was computed from.

```text
item                     rvi                qai                pcc                 evg
-----------------------------------------------------------------------------------------
everyday-tote      0.171 → 0.426      0.260 → 0.452      24.6 → 45.2      0.216 → ~0.387
trail-runner       0.421 → 0.617      0.361 → 0.489      25.0 → 35.9      0.150 → ~0.572
stoneware-mug      0.157 → 0.000      0.268 → 0.268      25.3 → 25.3      0.354 → ~0.511
linen-shirt        0.262 → 0.341      0.181 → 0.370      24.6 → 34.1      0.251 → ~0.513
desk-lamp          0.173 → 0.183      0.289 → 0.330      25.3 → 43.5      0.347 → ~0.520

  rvi Δ=+0.077   ·   qai Δ=+0.110   ·   pcc Δ=+11.8 / 100   ·   80 % of items improved
```
<sub>Real output of `csf score` on the synthetic catalog in [`examples/`](examples/). `~` marks an EVG forecast. The stoneware mug got no enrichment: RVI is competition-aware, so its search share falls while its neighbours improve, and EVG flags it as a top candidate for enrichment.</sub>

## Highlights

- 🔍 **Four scores, one engine.** Retrieval visibility (RVI), question
  answerability (QAI), persuasion-cue coverage (PCC) and a *predictive*
  expected visibility gain (EVG) that forecasts the uplift of enrichment from
  raw data, before you pay for it.
- 🧬 **Before / after is built into the data model.** Every fact is `SOURCE`
  or `ENRICHED`, with provenance and a review state (`PROPOSED → ACCEPTED |
  REJECTED`). You can score the feed, the accepted content, or a **candidate
  batch before anyone reviews it**.
- 🧾 **Reproducible by construction.** Each scored view is frozen as a
  content-hashed snapshot, and each score row links to its snapshot, run and
  configuration fingerprint.
- 🛡️ **Owner-aware merging.** Customer-owned attributes, such as the sizes and
  colours you sell, are never overwritten by generated content.
- ⚙️ **Onboard any catalog with configuration, not code.** One JSON *ingest
  profile* maps CSV feeds, enriched markdown or JSON documents onto the model.
  Intents, tier keywords and field weights are all overridable.
- 🔌 **One library, many channels.** A ports-and-adapters core behind a single
  `ScoringService`. The CLI and REST API are thin adapters, and adding gRPC,
  queues or serverless never touches scoring code.
- 🧩 **Pluggable everywhere.** You can add a metric in about 20 lines, or swap
  the embedder, the LLM, the question generator, the storage or the sinks.
- 🪶 **Light and offline by default.** It needs only numpy and scipy, and uses
  deterministic embeddings with no API keys. LLM and ML backends are optional
  extras.
- 🧯 **Warn, don't raise.** A metric that can't score an item records a skip
  reason, so one bad record never sinks a 100 000-item run.

## Stage 0: can the product be served at all?

Before any of the four scores mean anything, a product has to be **eligible to
appear**. A listing with a missing required attribute or a malformed GTIN
cannot serve, however good its content is — so a quality score computed on it
is measuring something nobody will ever see.

`csf gate` is that check. It is binary, deterministic, cites a primary source
for every rule, and **needs neither numpy nor scipy**, so it runs anywhere with
no install and no API key.

```bash
csf gate feed.xml                     # pass/fail per product, with reason codes
csf gate feed.xml --fail-under 15     # CI: fail only above 15% ineligible
csf gate feed.xml --quiet             # one line, for CI logs
```

```text
  Stage 0 eligibility gate

  Products checked   48
  Eligible           42  (87.5%)
  Ineligible         6

  Failures by rule
    REQUIRED_ATTRIBUTE_MISSING   1
    GTIN_CHECK_DIGIT             1
    PRICE_NO_CURRENCY            1
    AVAILABILITY_INVALID         1
    URL_NOT_ABSOLUTE             1
    GTIN_RESTRICTED_PREFIX       1

  6 of 48 products cannot serve in free listings or ads.
```

Exit codes: `0` pass, `2` invalid input, `4` gate failed — `4` rather than `1`
so CI can tell a failing gate from a crashing one.

The gate is a **pre-filter, not a metric**. Eligibility cannot sit inside a
compensatory average where a strong component masks a disqualifying failure,
which is exactly what the four scores are designed to do. Rules live as data in
[`rules/`](rules/); the specification is [docs/eligibility.md](docs/eligibility.md)
and [docs/conformance.md](docs/conformance.md) defines what a third-party
implementation must do to claim conformance.

**`--fail-under` exists for adoption.** Most catalogs fail something on the
first run, and a gate that breaks the build on day one gets deleted on day one.
Set a threshold you can meet, then ratchet it down.

## Four scores, one engine

| | Score | Question it answers | How | Kind |
|---|---|---|---|---|
| 🔎 | **RVI** — Retrieval Visibility Index | Will shoppers' queries find and rank this product? | Simulated retrieval over a traffic-weighted intent bank. Components for ranking (NDCG), coverage, semantic coverage, attribute completeness and generative-answer inclusion, combined by a weighted geometric mean. A text gate drops puffery, boilerplate and off-intent content. | paired, 0–1 |
| 💬 | **QAI** — Question Answerability Index | Can the page answer what shoppers (and AI assistants) ask? | A synthetic, weighted question set per category, answered from the page's evidence by an embedding, NLI or LLM judge. Reports lift and the questions that enrichment *unlocked*. | paired, 0–1 |
| ✨ | **PCC** — Persuasion Cue Coverage | Does the content give reasons to buy? | Content routed into descriptive, visual, brand and authority tiers, with saturating activation and an availability gate. | state, 0–100 |
| 📈 | **EVG** — Expected Visibility Gain | What would enriching this product be worth? | `η̂ · (ceiling − RVI_pre)` from raw data alone, with a cold-start prior or a learned uplift model, back-tested against observed POST scores. | predictive |

Every score reports **pre, post, Δ and normalised gain η**, which is the share of
the available headroom that enrichment actually captured. The formulas and
every tunable are in **[docs/scores.md](docs/scores.md)**.

## Quick start

```bash
git clone https://github.com/reevelabs-ai/commerce-scoring-framework.git
cd commerce-scoring-framework
pip install -e .              # core: numpy + scipy
# the Stage 0 gate alone needs no dependencies at all:
#   PYTHONPATH=src python3 -m commerce_scoring.channels.cli gate feed.xml
# optional extras:  .[ml]  learned EVG model  ·  .[llm]  LLM question generation & judges  ·  .[dev]
```

### Python

```python
from commerce_scoring import ScoringService

svc = ScoringService()
svc.create_catalog({"catalog_id": "shop"})

svc.add_items("shop", [{
    "key": "sku-42", "name": "Desk Lamp", "brand": "Lumen Works",
    "category": ["Home", "Lighting"], "attributes": {"color": "Matte Black"},
}])
svc.add_enrichments("shop", [{                     # written as PROPOSED
    "key": "sku-42", "model": "my-enricher-v1",
    "name": "Adjustable LED Desk Lamp with USB-C Charging",
    "attributes": {"material": "Powder-coated aluminium"},
    "sections": [{"heading": "Specifications",
                  "facts": [{"key": "Brightness", "value": "800 lumens, 5 dimming levels"}]}],
}])

preview = svc.score_catalog("shop", {"post_view": "CANDIDATE"})   # before review
svc.review("shop", {"state": "ACCEPTED"})
report = svc.score_catalog("shop")                                # what shoppers see
print(report["summary"]["pcc"])
```

The same service also exposes stateless calls, `score_documents(...)` and
`score_dimensions(...)`, for pipelines that don't need a catalog workspace. A
full walk-through is in [`examples/quickstart.py`](examples/quickstart.py).

### Command line

```bash
csf metrics
csf score --profile examples/profile.json \
          --csv examples/catalog.csv --markdown-dir examples/enriched     # feed + enriched markdown
csf score --profile examples/profile.json --items examples/items.json \
          --enrichments examples/enrichments.json --review none --post-view candidate
csf score-dimensions --input examples/pairs.json --format json | jq .summary
```

The output format can be `table`, `summary` or `json`, and `--out` writes the
full report. The exit codes are CI-friendly; see [docs/cli.md](docs/cli.md).

### REST API

```bash
csf serve --port 8080      # or: gunicorn 'commerce_scoring.channels.rest:create_app()'

curl -s -XPOST localhost:8080/v1/score/dimensions \
     -H 'Content-Type: application/json' -d @examples/pairs.json | jq .summary
```

The API offers catalog workspaces, document ingestion, review, scoring and
stored runs, plus stateless endpoints. Errors are typed and never leak
internals; see [docs/rest-api.md](docs/rest-api.md).

## How it works

```mermaid
flowchart LR
    subgraph Inputs
      F[Source feed<br/>CSV · rows · JSON]
      E[Enrichment<br/>LLM / human<br/>markdown · JSON]
    end
    F -->|SOURCE layer| M[(Layered catalog model<br/>provenance · review state)]
    E -->|ENRICHED layer · PROPOSED| M
    M -->|review| M
    M -->|SOURCE_ONLY view| PRE[PRE snapshot<br/>content-hashed]
    M -->|EFFECTIVE / CANDIDATE view| POST[POST snapshot<br/>content-hashed]
    PRE --> ENG{{Scoring engine}}
    POST --> ENG
    ENG --> RVI & QAI & PCC & EVG
    RVI -.uses.-> EVG
    RVI & QAI & PCC & EVG --> R[Report · score rows<br/>pre · post · Δ · η · skip reasons]
```

1. **Ingest.** The feed becomes the `SOURCE` layer. Enrichment becomes
   `ENRICHED` rows that start as `PROPOSED`, and a PRE snapshot is frozen
   *before* each item is touched.
2. **Review.** Accept or reject the enrichment per activity or per item.
   Nothing unreviewed leaks into the effective view.
3. **Score.** The engine resolves the PRE and POST views and runs the metrics
   in dependency order (EVG reuses the RVI of the same run). It writes
   traceable score rows and returns a report.

## Architecture

CSF is designed as a **library first**, with a clean ports-and-adapters split
so that new channels and new scores never collide.

```text
 channels   csf CLI  ·  REST (WSGI)  ·  your channel         ← thin: parse → call → render
               │  JSON-shaped dicts in/out · CSFError
 service    ScoringService · DTOs · CatalogStore port          ← use cases, validation, limits
               │
 core       ingest (schema · tabular · markdown · documents · profile)
            scoring (engine · registry · adapters · sources · sinks)
            algorithms (rvi · qai · pcc · evg — pure math)
               │
 model      layered items · view policies · snapshots · CatalogRepository port
```

| Extension point | Default | Bring your own |
|---|---|---|
| Metric (`MetricAdapter`, `StateMetric`) | RVI, QAI, PCC, EVG | `@register_metric()` |
| Storage (`CatalogRepository`, `CatalogStore`) | in-memory | SQL, document store, multi-tenant |
| Input / output (`SubjectSource`, `ScoreSink`) | catalog, static, JSONL | warehouse streams, metrics DB, queue |
| RVI (`EmbeddingBackend`, `WeightConfigStore`, intents) | hashed n-grams, generic intents | sentence embeddings, per-tenant λ, intents from your search logs |
| QAI (question generator, `AnswerabilityScorer`) | offline bank, embedding scorer | any LLM, NLI cross-encoder, LLM judge |
| Channel | CLI, REST | gRPC, Lambda, Airflow, notebooks |

There is more in [docs/architecture.md](docs/architecture.md).

## Extend it

**A new score in about 20 lines.** Once registered, it is available in Python,
the CLI and REST:

```python
from commerce_scoring.scoring import StateMetric, register_metric

@register_metric()
class AltTextCoverage(StateMetric):
    key, label, scale = "alt", "Alt-Text Coverage", 1.0

    def score_subject(self, subject, ctx):
        images = [m for m in subject.media if m.url]
        covered = sum(1 for m in images if (m.alt_text or "").strip())
        return (covered / len(images) if images else 0.0), {"images": len(images)}
```

```bash
csf score ... --metrics alt,pcc          # or  {"metrics": ["alt", "pcc"]}  over REST
```

The runnable version is [`examples/custom_metric.py`](examples/custom_metric.py).

**A new catalog, with no code at all.** Describe it in an ingest profile
covering the schema, the column mapping, the markdown mapping, the scoring
profile and the metric options:

```json
{"schema":  {"tenant_id": "my-store", "attributes": {"color": {"ownership": "CUSTOMER_OWNED"}}},
 "tabular": {"key": "url", "name": "title", "category": {"column": "breadcrumbs"},
             "attributes": {"color": "color", "size": {"column": "size", "per_row": true}}},
 "metrics": {"rvi": {"options": {"intents": [["linen shirt breathable", "male"]]}}}}
```

See [docs/ingest.md](docs/ingest.md) and the complete
[`examples/profile.json`](examples/profile.json).

## Project layout

```text
src/commerce_scoring/
  eligibility/  Stage 0 gate: GTIN, Merchant Center rules, feed readers (no numpy)
  model/        layered catalog entity model, views, snapshots, repository port
  ingest/       schema, tabular (CSV), markdown, documents, ingest profiles
  scoring/      engine, metric contract & registry, sources, sinks, adapters/
  algorithms/   RVI, QAI, PCC, EVG mathematics
  service/      ScoringService, DTOs, errors, catalog stores
  channels/     cli.py (csf), rest.py (WSGI)
rules/          Stage 0 rules as data (gmc/, gs1/) — contributable without touching code
scripts/        set_identity.py: replaces every placeholder before the first push
examples/       synthetic catalog, enrichment, profile, quickstart, custom metric
docs/           architecture, scores, ingest, CLI, REST, eligibility, conformance
tests/          unit + channel tests; data/feeds/ Stage 0 fixtures
```

## Quality bar

- 203 tests cover the model, ingestion, the engine, each metric, the Stage 0
  gate, the service, and the CLI and REST channels (the channels are driven
  without sockets). Every Stage 0 reason code has a feed fixture that isolates
  it, and a test fails if a new rule ships without one.
- CI runs the suite on Python 3.10 – 3.13, with lint, packaging and example
  runs. The Stage 0 gate is additionally exercised on Python 3.9 — the oldest
  interpreter the package supports, and the system Python on RHEL 9.
- A **dependency guard** runs the gate in a subprocess and fails if it has
  pulled numpy or scipy, so Stage 0 stays installable-free.
- A **guard test** keeps machine-local paths out of shipped code, so the
  library, examples and docs stay reproducible on any machine.

## Roadmap

- [ ] SQL-backed `CatalogRepository` / `CatalogStore` (SQLite / Postgres)
- [ ] Sentence-embedding backend for RVI and QAI
- [ ] OpenAPI spec for the REST channel
- [ ] Async job API for very large catalogs
- [ ] Locale-aware intents and multilingual scoring
- [ ] Dashboard sink (score trends per category and per enrichment model)

Ideas and PRs are welcome, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) for the dev setup, the architecture
rules and how to add metrics, channels and stores. This project follows the
[Code of Conduct](CODE_OF_CONDUCT.md). To report a security issue, see
[SECURITY.md](SECURITY.md).

## License

[Apache License 2.0](LICENSE).
