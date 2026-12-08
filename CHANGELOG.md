# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [2.1.0] — 2026-12-07

### Added
- **Stage 0 — the Listing Eligibility Gate.** `commerce_scoring.eligibility` and the
  `csf gate` subcommand: a binary, deterministic check for whether a listing
  can be served at all, covering Merchant Center required attributes and GS1
  GTIN validity (length, check digit, restricted and coupon prefixes).
  It is a pre-filter, not a registered metric — eligibility cannot sit inside
  a compensatory average. See `docs/eligibility.md`.
- `--fail-under PCT`, so a catalog that already fails something can adopt the
  gate in CI and ratchet the threshold down rather than breaking the build on
  day one. `--quiet` and `--format json` for CI and tooling.
- Rules as data in `rules/gmc/` and `rules/gs1/`, each citing a primary source,
  so a rule can be contributed without touching library code.
- Feed fixtures in `tests/data/feeds/`: `valid` (3), `invalid` (18, one rule
  isolated per product), `mixed` (48 XML + 10 TSV, 6 ineligible across six
  rules), `edge` (GTIN-8/12/14, separators, non-Latin text) and `require-gtin`
  (1, eligible until a GTIN is demanded — the one conditional rule, which
  cannot be isolated in `invalid/`). Between them the fixtures cover every
  reason code the gate can emit, and a test enforces it, so a rule can no
  longer ship without a fixture.
- `docs/conformance.md` — what a third-party implementation must do to claim
  Stage 0 conformance.
- `gain` on every score row (Hake's normalised gain, `(post − pre)/(scale − pre)`)
  and `mean_gain` in each metric's run summary.
- `GOVERNANCE.md`, `MAINTAINERS`, `AUTHORS`, `CITATION.cff`.
- `scripts/set_identity.py` — replaces every placeholder in one command;
  CI runs it with `--check` so none can reach a release.

### Fixed
- `mixed/feed.tsv` row SKU-0003 carried `899.00` where the XML carries
  `1342.00 INR`, so the delimited fixture failed 2 of 10 against the XML's
  1 of 10. The TSV is now a faithful projection of the first ten XML rows over
  its narrower column set, and the test that pinned the divergence now pins
  its absence.

### Changed
- **The four scores are renamed** so each name says what it measures
  (rationale in `docs/scores.md#naming`). Reports use the new keys only.

  | Old | New |
  |---|---|
  | `pss` Product Searchability Score | `rvi` Retrieval Visibility Index |
  | `pas` Product Answerability Score | `qai` Question Answerability Index |
  | `pps` Product Persuasion Score | `pcc` Persuasion Cue Coverage |
  | `ehs` Enrichment Headroom Score | `evg` Expected Visibility Gain |

  "Gap closure" is now "normalised gain" (η), and Stage 0 is the
  "Listing Eligibility Gate". Modules, classes and functions follow the new
  names (`algorithms/rvi.py`, `RVIEngine`, `RVIMetric`, `expected_visibility_gain`,
  `estimate_rvi_pre`, `QuestionAnswerabilityResult`, …). EVG detail keys are
  now `rvi_pre`, `rvi_pre_basis`, `rvi_post_observed`.
- `csf` no longer constructs a `ScoringService` for subcommands that do not
  need one, so `csf gate` runs without numpy or scipy. A test enforces this.
- Exit code `4` added across the CLI: "gate failed". `1` stays reserved for an
  unexpected error, so CI can distinguish the two.

### Deprecated
- Old metric keys `pss`, `pas`, `pps`, `ehs` anywhere a key is accepted
  (registry, metrics config, ingest profiles, request `metrics` and `options`).
- Option `use_observed_pss` (use `use_observed_rvi`).
- Environment prefix `PSS_WEIGHTS__` (use `RVI_WEIGHTS__`; it wins on conflict).
- Module paths `algorithms.{pss,pas,pas_questions,pas_scorers,pps,ehs}` and
  `scoring.adapters.{pss,pas,pps,ehs}`; old attribute names forward to the new ones.
- The `eta` field on score rows and `ItemScore.eta` (use `gain`).

All aliases warn with `DeprecationWarning` and will be removed in 3.0.


## [2.0.0] — 2026-10-30

First public release.

### Added
- **Layered catalog model** — every fact carries a `SOURCE` or `ENRICHED`
  layer, provenance (activity, model, timestamp) and a review state
  (`PROPOSED` / `ACCEPTED` / `REJECTED`); content-hashed PRE snapshots.
- **View policies** `SOURCE_ONLY`, `EFFECTIVE`, `CANDIDATE` — score what
  shoppers see today, after review, or before anyone has reviewed.
- **Four metrics** behind one engine: PSS (searchability), PAS
  (answerability), PPS (persuasion) and EHS (enrichment headroom, predictive,
  composed on PSS).
- **Metric kinds** `STATE`, `PAIRED`, `PREDICTIVE`, with dependency ordering
  (`uses`) and warn-don't-raise skip reasons.
- **Config-driven ingestion** — `CatalogSchema`, `TabularMapping` (CSV / rows),
  `MarkdownMapping` (enriched markdown) and JSON documents, all bundled in one
  ingest profile; onboarding a catalog needs no code.
- **`ScoringService`** application layer with typed, channel-neutral errors.
- **Channels:** `csf` CLI and a dependency-free WSGI REST API (`/v1`).
- Ports for storage (`CatalogStore`, `CatalogRepository`), subject sources and
  score sinks.
- Synthetic examples, docs, CI and a guard test that keeps machine-local paths out of
  shipped code.
