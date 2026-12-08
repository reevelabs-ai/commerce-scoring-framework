# Architecture

The Commerce Scoring Framework (CSF) is a library first. Every way of using it
— Python, the `csf` CLI, the REST API, or a channel you add — goes through the
same application service, so behaviour is identical everywhere and new
channels never touch scoring code.

```
                ┌──────────────┐   ┌──────────────┐   ┌──────────────────────┐
  channels      │  csf  (CLI)  │   │ REST  (WSGI) │   │ your channel (gRPC,  │
                │  argparse    │   │  /v1/...     │   │ queue, notebook, …)  │
                └──────┬───────┘   └──────┬───────┘   └──────────┬───────────┘
                       │  JSON-shaped dicts in / out, CSFError    │
                ┌──────▼──────────────────▼──────────────────────▼───────────┐
  service       │ ScoringService   DTOs (ScoreRequest, ReviewRequest, …)     │
                │                  CatalogStore port  ·  typed errors        │
                └──────┬───────────────────────┬─────────────────────────────┘
                       │                       │
                ┌──────▼────────┐       ┌──────▼──────────────────────────────┐
  core          │ ingest        │       │ scoring                             │
                │ schema        │       │ ScoringEngine · MetricRegistry      │
                │ tabular (CSV) │       │ SubjectSource ports · ScoreSink     │
                │ markdown      │       │ adapters: rvi · qai · pcc · evg     │
                │ documents     │       └──────┬───────────────┬──────────────┘
                │ profile       │              │               │
                └──────┬────────┘              │        ┌──────▼──────────────┐
                       │                       │        │ algorithms (pure    │
                ┌──────▼───────────────────────▼──┐     │ math: rvi, qai,     │
  model         │ CatalogItem · layers · views ·  │     │ pcc, evg)           │
                │ snapshots · CatalogRepository   │     └─────────────────────┘
                └─────────────────────────────────┘
```

## Layers and the dependency rule

Dependencies point inward only.

| Package | Responsibility | Depends on |
|---|---|---|
| `model` | The layered catalog entity model: items, `SOURCE`/`ENRICHED` facets, review states, provenance, view policies, content-hashed snapshots, score rows, the `CatalogRepository` port and an in-memory implementation. | nothing |
| `algorithms` | The mathematics of each score, written against plain dimension bags. No knowledge of the entity model or of channels. | numpy, scipy |
| `ingest` | Turns external data into entities, driven entirely by configuration: `CatalogSchema`, `TabularMapping`, `MarkdownMapping`, item/enrichment documents, `IngestProfile`. | `model` |
| `scoring` | The engine: `ScoringSubject`s, metric adapters and their registry, metric configuration, subject sources and score sinks. Only `catalog_source` and `sinks` know the entity model. | `model`, `algorithms` |
| `service` | Use cases as methods that take and return JSON-shaped values and raise only `CSFError`. Owns validation (DTOs), limits and catalog workspaces (`CatalogStore`). | `ingest`, `scoring`, `model` |
| `channels` | Thin adapters: parse transport input → call the service → render output, map `CSFError` to exit codes / HTTP statuses. | `service` |

`import commerce_scoring` is light: numpy/scipy load only when a metric runs.

## Ports (extension points)

| Port | Protocol / base | Default | Swap in |
|---|---|---|---|
| Metric | `scoring.MetricAdapter`, `scoring.StateMetric` | RVI, QAI, PCC, EVG | `@register_metric()` your class |
| Catalog persistence | `model.CatalogRepository` | `InMemoryCatalogRepository` | a SQL / document-store repository |
| Catalog workspaces | `service.CatalogStore` | `InMemoryCatalogStore` | multi-tenant DB-backed store |
| Scoring input | `scoring.SubjectSource` | `CatalogSubjectSource`, `StaticSubjectSource` | stream subjects from a warehouse |
| Scoring output | `scoring.ScoreSink` | `CatalogScoreSink`, `JsonlScoreSink` | a metrics DB, a queue, a dashboard |
| Ingest format | `ingest.DocumentLoader` documents | CSV / rows, enriched markdown, JSON | any reader that emits documents |
| RVI embeddings & weights | `EmbeddingBackend`, `WeightConfigStore` | hashed n-gram embedder, λ defaults | a sentence-embedding model, per-tenant λ |
| QAI questions & judge | `AnswerabilityScorer`, LLM | offline bank + embedding scorer | an LLM question generator, NLI, LLM judge |

## Why "before vs after" is a first-class concept

Each item stores facts in two layers. Source data from the retailer's feed is
`SOURCE`; anything an enrichment process proposes is `ENRICHED`, carries
provenance (activity, model, timestamp) and a review state.

```
SOURCE   ──────────────────────────────────────────►  always visible
ENRICHED ── PROPOSED ──► ACCEPTED ──► visible in EFFECTIVE
                    └──► REJECTED ──► never visible
```

A **view policy** resolves the layers once, for every facet:

| Policy | Shows | Used for |
|---|---|---|
| `SOURCE_ONLY` | the original feed | the **PRE** subject |
| `EFFECTIVE` | source + *accepted* enrichment | the **POST** subject (default) |
| `CANDIDATE` | source + proposed + accepted | scoring enrichment **before review** |

Ownership decides conflicts: a `CUSTOMER_OWNED` attribute (price-bearing
colour names, sizes, …) keeps its source value even when enrichment proposes
another. Every scored view is frozen as a content-hashed snapshot, so each
score row points at the exact data it was computed from, and re-scoring
unchanged data is idempotent.

## Metric kinds

| Kind | Meaning | Example |
|---|---|---|
| `STATE` | a function of one view, scored on PRE and POST independently | PCC |
| `PAIRED` | needs both views in one call (shared dimension universe / question set) | RVI, QAI |
| `PREDICTIVE` | reads PRE only and forecasts POST; back-tested when POST exists | EVG |

The engine orders metrics by their soft dependencies (`uses`): EVG uses the
observed RVI-pre of the same run when RVI is selected. A metric that cannot
run is **skipped with a reason** (`disabled`, `missing_pre`, `compute_error`,
…) — one bad item or metric never fails a run.

## Adding a channel

A channel is a few dozen lines: build a `ScoringService` (or receive one),
call it with dicts, render dicts. Example — an AWS-Lambda-style handler:

```python
from commerce_scoring import ScoringService, CSFError

svc = ScoringService()

def handler(event, _context):
    try:
        return {"statusCode": 200, "body": svc.score_documents(event["body"])}
    except CSFError as e:
        return {"statusCode": e.status, "body": e.to_dict()}
```

## Concurrency and limits

* `ScoringService` is thread-safe: each catalog has its own re-entrant lock;
  the in-memory store guards creation and deletion.
* Engines are immutable after construction; RVI engines are cached per intent
  bank, so query embeddings are built once.
* Limits: records per request (`max_items_per_request`, default 10 000),
  catalogs per store (`max_catalogs`), REST body size (`max_body_bytes`, 20 MB).
