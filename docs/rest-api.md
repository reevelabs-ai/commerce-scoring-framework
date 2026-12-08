# REST API

`commerce_scoring.channels.rest` is a dependency-free WSGI app over
`ScoringService`. It speaks JSON in and JSON out, under the `/v1` prefix.

```bash
csf serve --host 127.0.0.1 --port 8080                     # development (threaded stdlib server)
gunicorn -w 4 'commerce_scoring.channels.rest:create_app()'  # production, any WSGI server
```

> The app has **no authentication or TLS**. Run it behind your API gateway or
> auth proxy. See [SECURITY.md](../SECURITY.md).

## Endpoints

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/v1/health` | — | `{"status": "ok", "version"}` |
| GET | `/v1/metrics` | — | registered metrics with kind, scale, dependencies |
| POST | `/v1/score/dimensions` | `{pairs, metrics?, request?}` | score report (**stateless**, no entity model) |
| POST | `/v1/score/documents` | `{schema?, scoring?, metrics?, items, enrichments?, review?, request?}` | score report + ingest stats (**stateless**) |
| GET | `/v1/catalogs` | — | `{"catalogs": [ids]}` |
| POST | `/v1/catalogs` | `{catalog_id?, schema?, scoring?, metrics?}` | **201** catalog description |
| GET | `/v1/catalogs/{id}` | — | items, enrichment states, activities, runs |
| DELETE | `/v1/catalogs/{id}` | — | **204** |
| POST | `/v1/catalogs/{id}/items` | `[item documents]` | **201** `{created, skipped_existing, item_ids}` |
| POST | `/v1/catalogs/{id}/enrichments` | `[docs]` or `{documents, review_state?, batch_label?}` | `{applied, no_item, already_applied}` |
| POST | `/v1/catalogs/{id}/review` | `{state, activity_id?, item_ids?}` | `{rows_updated, …description}` |
| POST | `/v1/catalogs/{id}/score` | score request | score report |
| GET | `/v1/catalogs/{id}/runs/{run_id}` | — | the stored run and every score row |

Document formats are described in [ingest.md](ingest.md).

### Score request

```json
{"metrics": ["rvi", "pcc"],          // default: every enabled metric
 "phases": ["PRE", "POST"],          // or just one of them
 "post_view": "EFFECTIVE",           // or "CANDIDATE" = include PROPOSED enrichment (pre-review)
 "options": {"pcc": {"weights": {"authority": 0.4}}},   // per-run metric options
 "item_ids": null,                   // restrict to these items
 "debug": false}                     // keep multi-line diagnostic warnings
```

Unknown fields are rejected with a 400 error, so typos surface immediately.

### Score report

```json
{"run_id": "30b23d27-…", "phases": ["PRE", "POST"],
 "summary": {"pcc": {"n": 2, "modes": ["STATE"], "mean_pre": 24.96, "mean_post": 38.805,
                     "mean_delta": 13.845, "share_improved": 1.0, "mean_predicted_post": null}},
 "scores": {"pcc": [{"subject_id": "acdcb66e-…", "metric": "pcc", "mode": "STATE",
                     "pre": 24.64, "post": 34.07, "delta": 9.43, "eta": 0.125,
                     "predicted_post": null, "details": {"pre": {…}, "post": {…}}}]},
 "items": {"acdcb66e-…": "linen-shirt"},
 "skipped": {}, "warnings": []}
```

## Walk-through

```bash
H='Content-Type: application/json'
curl -s -XPOST localhost:8080/v1/catalogs -H "$H" -d '{"catalog_id": "shop"}'
curl -s -XPOST localhost:8080/v1/catalogs/shop/items       -H "$H" -d @examples/items.json
curl -s -XPOST localhost:8080/v1/catalogs/shop/enrichments -H "$H" -d @examples/enrichments.json

# Preview: what would the proposed enrichment be worth?
curl -s -XPOST localhost:8080/v1/catalogs/shop/score -H "$H" -d '{"post_view": "CANDIDATE"}'

# Accept it, then score what shoppers will actually see
curl -s -XPOST localhost:8080/v1/catalogs/shop/review -H "$H" -d '{"state": "ACCEPTED"}'
curl -s -XPOST localhost:8080/v1/catalogs/shop/score  -H "$H" -d '{}' | jq .summary

# One-shot, stateless
curl -s -XPOST localhost:8080/v1/score/dimensions -H "$H" -d @examples/pairs.json | jq .summary
```

## Errors

Every error has the same shape:

```json
{"error": {"code": "invalid_request", "message": "pairs must be a non-empty list", "details": {…}}}
```

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_request` | validation failure, malformed JSON, too many records |
| 404 | `not_found` | unknown route, catalog or run |
| 405 | `method_not_allowed` | the path exists but the method doesn't |
| 409 | `conflict` | the catalog id already exists, or the catalog limit was reached |
| 413 | `payload_too_large` | the body exceeds `max_body_bytes` (20 MB by default) |
| 415 | `unsupported_media_type` | the body is not `application/json` |
| 500 | `internal_error` | unexpected failure (details go to the server log only) |

## Embedding the app

```python
from commerce_scoring import ScoringService
from commerce_scoring.channels.rest import create_app
from commerce_scoring.service import InMemoryCatalogStore

app = create_app(ScoringService(InMemoryCatalogStore(max_catalogs=50), max_items_per_request=2000),
                 max_body_bytes=5 * 1024 * 1024)
```

Local-file ingestion (`load_files`) is intentionally not exposed over HTTP.
