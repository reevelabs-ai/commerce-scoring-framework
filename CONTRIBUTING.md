# Contributing

Thanks for helping make product content measurable. This guide covers the dev
loop, the architecture rules that keep the framework extensible, and how to add
the three most common contributions: a **metric**, a **channel** and a **catalog
onboarding profile**.

## Dev setup

```bash
git clone https://github.com/reevelabs-ai/commerce-scoring-framework.git
cd commerce-scoring-framework
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
ruff check src tests examples
```

Python 3.9+ is supported; CI runs 3.9 – 3.12.

## Contributing a Stage 0 rule

The most useful thing you can contribute is a rule. Rules are YAML in
[`rules/`](rules/), not code, specifically so that someone who has fought
Merchant Center disapprovals for two years can add one without reading the
implementation.

A rule needs three things, and the review will tell you which is missing:

1. **A primary source** — a platform specification or an issuing-body standard,
   linked, with the relevant text quoted. "We have seen this cause problems" is
   a useful issue, but it is not yet a rule.
2. **Disqualifying behaviour** — failing it must prevent the product serving.
   If it degrades visibility without preventing it, it belongs in a metric, not
   the gate.
3. **Two fixtures** — one product that fails it, one that passes.

The fixtures are the contract. `tests/data/feeds/invalid/feed.xml` holds one
product per failure mode, each product's `id` naming the rule it isolates, and
CI asserts every product there fails **exactly one** rule. When you add a rule,
add a product that isolates it; if your rule also fires on an existing fixture
product, fix the fixture rather than the test.

Two constraints that will get a rule rejected regardless of merit:

* **It must be deterministic.** Arithmetic, string comparison or schema
  validation. A rule needing a model call, a network request or a judgement
  call cannot be a Stage 0 rule.
* **It must not add a dependency.** `commerce_scoring.eligibility` imports
  neither numpy nor scipy, and a test enforces that in a subprocess. The gate
  running with nothing installed is the point of it.

Full specification: [docs/eligibility.md](docs/eligibility.md).

## Architecture rules

The library is layered as ports-and-adapters (see [docs/architecture.md](docs/architecture.md)).
PRs are reviewed against these rules:

1. **Dependencies point inward.** `channels → service → scoring / ingest → model`.
   `model` imports nothing from the package; `scoring` never imports `service`
   or `channels`; no core module knows about HTTP, argparse or files on disk
   (except the explicit file readers in `ingest`).
2. **Channels are thin.** A channel translates its I/O into `ScoringService`
   calls and maps `CSFError` to its own idiom (exit code, HTTP status). No
   business logic in `channels/`.
3. **Warn, don't raise, while scoring.** A metric that cannot score an item
   returns a skip reason; one bad item never fails a run.
4. **Generic by default, configurable per catalog.** Anything that is specific
   to a retailer, vertical or language (intents, tier keywords, field weights,
   column names, section headings) is a default that the ingest profile or the
   metric `options` can override — never a hard-coded constant.
5. **Nothing private or machine-specific in shipped code.** Fixtures are
   synthetic and committed; real catalog data never is.
   `tests/test_generic_main_code.py` fails the build if a machine-local path
   appears in `src/`, `examples/`, `docs/` or `README.md`.

## Adding a metric

1. Put the pure math in `src/commerce_scoring/algorithms/<name>.py` (no
   framework imports, no I/O).
2. Write an adapter in `src/commerce_scoring/scoring/adapters/<name>.py`:
   subclass `StateMetric` (implement `score_subject`) for a score of one view,
   or `MetricAdapter` (implement `compute`) for `PAIRED` / `PREDICTIVE` metrics.
   Declare `key`, `label`, `kind`, `scale` and, if needed, `required_phases`
   and `uses`; read tunables with `self.opt(ctx, "name", default)`.
3. Decorate it with `@register_metric()` and import it from
   `scoring/adapters/__init__.py`.
4. Add tests and document the math in [docs/scores.md](docs/scores.md).

It is now available in Python, the CLI (`--metrics name`) and REST
(`"metrics": ["name"]`) with no channel changes. A complete, runnable example
is [examples/custom_metric.py](examples/custom_metric.py).

## Adding a channel

Create `src/commerce_scoring/channels/<name>.py` that constructs (or receives)
a `ScoringService` and calls its methods with JSON-shaped values. Map
`CSFError.status` / `.code` to your transport. Add tests that drive the channel
without network I/O (see `tests/test_rest.py`).

## Adding a storage backend

Implement the `CatalogStore` protocol (`create/get/list/delete`) and hand out
repositories that satisfy `model.CatalogRepository`, then pass it to
`ScoringService(store=...)`.

## Onboarding a real catalog

Write an ingest profile JSON (schema + tabular/markdown mappings + scoring
options) — no code required. See [docs/ingest.md](docs/ingest.md).

A regression test against data you cannot commit belongs in a private fork,
reading its paths from environment variables so the public suite skips it
cleanly when they are unset.

## Commit & PR hygiene

* One logical change per PR; include tests.
* Update `CHANGELOG.md` under *Unreleased*.
* If a change moves scores, paste before/after numbers on `examples/` in the PR.
* By contributing you agree your work is licensed under Apache-2.0.
