# Ingesting a catalog

Onboarding a catalog takes **configuration, not code**. One JSON *ingest
profile* describes the catalog's schema, how to read its feed and its
enrichment output, and how its entities map onto the scores.

```json
{
  "schema":   { "...": "CatalogSchema: tenant, taxonomy, attribute dictionary" },
  "tabular":  { "...": "TabularMapping: how to read the CSV / row feed" },
  "markdown": { "...": "MarkdownMapping: how to read enriched markdown files" },
  "scoring":  { "...": "ScoringProfile: entity → score inputs" },
  "metrics":  { "rvi": {"options": {}}, "pcc": {"options": {}} }
}
```

A complete example is [`examples/profile.json`](../examples/profile.json).
Every section is optional except `tabular`, which is required when you load a
CSV.

## `schema`: CatalogSchema

```json
{"tenant_id": "demo-store", "taxonomy_id": "site", "external_source": "demo-feed",
 "null_tokens": ["", "N/A", "null", "-"],
 "attributes": {
   "color":   {"ownership": "CUSTOMER_OWNED", "label": "Color"},
   "size":    {"ownership": "CUSTOMER_OWNED", "multi_valued": true},
   "material": "TEXT",
   "gender":  {"data_type": "ENUM"},
   "on_sale": {"data_type": "BOOLEAN"}}}
```

* `data_type` is one of `TEXT` (default), `ENUM`, `BOOLEAN`, `NUMBER`,
  `DECIMAL` or `URL`. A value that cannot be parsed falls back to text and
  never raises.
* `ownership` decides layer conflicts:
  * `CUSTOMER_OWNED`: source always wins;
  * `CONTESTED` (default): accepted enrichment wins;
  * `ENRICHMENT_OWNED`.
* `null_tokens` are feed placeholders that mean "no value".
* Attributes that are not declared but appear in documents are added
  automatically as `TEXT` / `CONTESTED`.

## `tabular`: CSV and row feeds

Rows that share the `key` column are grouped into one item, for example one
row per size.

```json
{"key": "url", "external_id": "product_id", "name": "title", "brand": "brand",
 "description": "description",
 "category": {"column": "breadcrumbs", "separator": ">"},
 "attributes": {"color": "color", "size": {"column": "size", "per_row": true}},
 "identifiers": {"SKU": {"column": "sku", "per_row": true}, "GTIN": "gtin"},
 "media": [{"column": "image", "role": "HERO"},
           {"column": "more_images", "role": "ADDITIONAL", "split": "urls"}],
 "offer": {"price": "price", "sale_price": "sale_price", "currency": "currency",
           "quantity": {"column": "stock", "aggregate": "sum"}},
 "varies_by": ["size"],
 "delimiter": ","}
```

A column reference is either a column name or an object with these fields:

| Field | Meaning |
|---|---|
| `column` | the source column |
| `per_row` | collect the distinct values of every row in the group (default: first row only) |
| `split` | `"urls"` (comma-separated URLs whose query strings contain commas) or a literal separator |
| `aggregate` | `"first"` (default) or `"sum"` (for example, stock across variants) |
| `separator` | path separator for `category` (default `>`) |

Prices accept `"95.00"`, `"95.00 USD"` or `"$95"`.

## `markdown`: enriched markdown

Many enrichment pipelines, LLM or human, write one markdown file per product:
YAML-style frontmatter plus `## Section` headings. The parser understands:

* frontmatter `key: value` and `key:` + `  - item` lists;
* `- **Key**: value` bullets, with indented `  - sub_key: value` sub-bullets
  kept as extras;
* markdown tables (the header row and the `|---|` separator are skipped; the
  first cell becomes the fact key);
* any other line, as free text.

```json
{"key_field": "url", "model_field": "model", "timestamp_field": "enriched_at",
 "name_field": "name", "description_field": null, "category_field": "category",
 "category_separator": ">",
 "attribute_fields": ["material", "care", "capacity"],
 "alt_text_section": "image_alt_texts", "alt_text_prefix": "alt_text_img_",
 "alt_text_url_extra": "image_url",
 "skip_sections": ["internal_notes"], "extension": ".md"}
```

The alt-text section binds each `alt_text_img_<role>` bullet to its image. The
image is matched through the `image_url` sub-bullet (normalised URL), so no
duplicate media is created. See
[`examples/enriched/`](../examples/enriched) for complete files.

## Documents: the universal format

Every reader produces **documents**: plain JSON objects. The REST API and
`ScoringService` accept documents directly, so any other source (a PIM
export, a warehouse query, a streaming job) only has to emit them. Every
field except `key` is optional.

**Item document** (SOURCE layer):

```json
{"key": "https://shop.example.com/p/linen-shirt", "external_id": "P-400",
 "name": "Linen Shirt", "brand": "Northwind", "description": "…",
 "category": ["Men", "Clothing", "Shirts"],
 "attributes": {"color": "White", "size": ["S", "M", "L"]},
 "identifiers": {"SKU": ["NW-LIN-S", "NW-LIN-M"]},
 "media": [{"url": "https://img.example.com/linen/hero.jpg", "role": "HERO"}],
 "offer": {"price": "68.00", "currency": "USD", "quantity": "22"},
 "varies_by": ["size"]}
```

**Enrichment document** (ENRICHED layer, one per item per enrichment run):

```json
{"key": "https://shop.example.com/p/linen-shirt",
 "model": "example-enricher-v1", "enriched_at": "2026-01-15T10:00:00Z",
 "name": "Relaxed-Fit Linen Button-Down Shirt — White",
 "category": ["Men", "Clothing", "Shirts", "Casual Shirts"],
 "attributes": {"material": "100% European flax linen"},
 "sections": [{"heading": "Fit & Sizing",
               "facts": [{"key": "Fit", "value": "Relaxed through the chest"}]},
              {"heading": "Story", "text": "Woven from European flax."}],
 "alt_texts": [{"role": "HERO", "image_url": "https://img.example.com/linen/hero.jpg",
                "text": "White linen button-down shirt, front view"}]}
```

Loading semantics:

* Enrichment is written **PROPOSED**. Nothing reaches the `EFFECTIVE` view
  until it is reviewed (`review` → `ACCEPTED` / `REJECTED`, optionally per
  activity or per item).
* A **PRE snapshot** of each item is frozen *before* its enrichment is
  applied, so POST scores always trace back to the exact unenriched data.
* Each `(batch, model)` pair becomes one enrichment *activity* with
  provenance.
* Re-applying the same enrichment is a no-op (`already_applied`). Documents
  for unknown keys are counted as `no_item`.

## `scoring`: ScoringProfile

```json
{"title_field": "NAME", "description_field": "LONG_DESCRIPTION",
 "exclude_attributes": ["on_sale"], "taxonomy_id": null,
 "alt_text_key": "IMAGE ALT-TEXTS"}
```

`exclude_attributes` keeps operational flags (outlet, on-sale, internal codes)
out of the scored content.

## `metrics`: per-metric configuration

```json
{"rvi": {"options": {"intents": [["linen shirt breathable", "male"], ["gift for him", "male"]]}},
 "pcc": {"options": {"section_tiers": {"fit_sizing": "descriptive"}}},
 "evg": {"options": {"field_weights": {"name": 0.3, "breadcrumbs": 0.2, "material": 0.5}}},
 "qai": {"enabled": false}}
```

Per-run overrides go in the score request: `{"options": {"pcc": {...}}}`.
See [scores.md](scores.md) for every option.

## Keeping private catalog data out of the repository

A real catalog is onboarded with a profile that lives *outside* the shipped
code — onboarding never means editing the library. Keep any regression test
against data you cannot publish in a private fork, reading its paths from
environment variables so the public suite skips it when they are unset.

CI fails if a machine-local path appears in `src/`, `examples/`, `docs/` or
`README.md`.
