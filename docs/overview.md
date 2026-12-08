# Overview

A one-page picture of what this framework does, who uses it, and what it does
not claim. For the formulas see [scores.md](scores.md); for the architecture
see [architecture.md](architecture.md).

---

Retailers spend heavily on rewriting product content — titles, attributes,
FAQs, specifications, alt-text — and increasingly generate it with LLMs. Three
questions usually go unanswered:

1. **Did it work?** Are these products now easier to find, in site search, in
   search engines and in AI shopping assistants?
2. **Where should the next budget go?** Which products would gain most?
3. **Should we accept this batch?** Is a set of proposed content good enough to
   publish before a person reviews every item?

A/B tests and traffic analytics answer them slowly, need live traffic, and
arrive after the money is spent. This framework answers them offline.

![How the framework fits together](img/pipeline.svg)

## The two stages

**Stage 0 — the Listing Eligibility Gate.** Binary. A product with a missing required
attribute or a malformed GTIN cannot be served at all, so this is tested first
and separately. It is deterministic, cites a primary source for every rule, and
needs neither numpy nor scipy — so it runs with nothing installed.

It is deliberately *not* a metric. The four scores are compensatory, meaning a
strong component offsets a weak one, which is right for quality and wrong for a
disqualifying constraint: good content would mask a malformed identifier that
makes the product invisible. See [eligibility.md](eligibility.md).

**Stage 1 — the scoring engine.** Four metrics over the products that can
actually appear, each reporting pre, post, Δ and normalised gain η.

| Score | Answers | Kind |
| --- | --- | --- |
| **RVI** Retrieval visibility | Will shoppers' queries find and rank this product, including in AI answers? | paired, 0–1 |
| **QAI** Question answerability | Can the page answer what shoppers and assistants ask? | paired, 0–1 |
| **PCC** Persuasion cues | Does the content give reasons to buy? | state, 0–100 |
| **EVG** Expected gain | What would enriching this product be worth? | predictive |

## Who uses it, and for what

| | Wants | Does | Gets |
| --- | --- | --- | --- |
| **Content ops** | To know whether a batch of generated content is worth accepting, before publishing it | `csf score --post-view candidate` | Pre, post and Δ per product, and the questions enrichment unlocked |
| **Merchandising** | To know which products to enrich first, out of eighty thousand | Ranks the catalog by EVG | A forecast of what enrichment would capture |
| **E-commerce ops** | To know how much of the catalog cannot be sold through surfaces already paid for | `csf gate feed.xml` | Every ineligible SKU with the attribute at fault — a work list, not a grade |
| **Platform engineering** | A feed change to never silently make products invisible | `csf gate feed.xml --fail-under 15` in CI | A failed build the moment eligibility regresses past a chosen threshold |
| **Agencies** | To audit a catalog they did not build, with something defensible in front of a client | Gate, then score | A cited, reproducible finding rather than a proprietary number |
| **Data science** | A reproducible benchmark | Back-tests EVG forecasts against realised lift | Content-hashed snapshots, run IDs and config fingerprints on every row |

## What it does not claim

Worth stating plainly, because a measurement tool that oversells itself is
worse than none.

- **The four scores are proxies, not measured revenue.** They use simulated
  retrieval over an intent bank and synthetic question sets. How closely they
  track reality depends on calibration, and the largest single lever is an
  intent bank mined from real search logs rather than the generic default.
- **RVI is corpus-relative.** Score a representative set of products together;
  a single product scored alone is not meaningful.
- **The evidence behind the four is uneven.** A prior literature review rated
  RVI and QAI *stands with modification*, and PCC and EVG *needs rethink* —
  the persuasion and uplift evidence is the weaker part. EVG ships a
  cold-start heuristic by default; the learned uplift route needs a labelled
  corpus before its forecasts should be trusted.
- **There is no validation harness yet.** No uncertainty or sensitivity
  analysis over the modelling choices, and no criterion validity against
  measured outcomes. Until that exists, Stage 1 has no conformance level and
  the scores should be read as directional.

Stage 0 carries none of those caveats: it is arithmetic against published
specifications, and either a product satisfies them or it does not.

## Next

* [eligibility.md](eligibility.md) — the Stage 0 specification
* [conformance.md](conformance.md) — what an independent implementation must do
* [scores.md](scores.md) — the formulas and every tunable
* [architecture.md](architecture.md) — ports, adapters and the data model
* [cli.md](cli.md) · [rest-api.md](rest-api.md) · [ingest.md](ingest.md)
