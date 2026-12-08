# The scores

CSF ships four complementary scores. Each answers a different question about a
product page. Each one is computed on the **PRE** view (source feed only) and
on the **POST** view (source plus accepted enrichment), so you can see what
enrichment actually changed.

| Score | Question it answers | Kind | Range |
|---|---|---|---|
| **RVI**: Retrieval Visibility Index | *Will shoppers' queries find this product, and rank it?* | PAIRED | 0–1 |
| **QAI**: Question Answerability Index | *Can the page answer the questions shoppers ask (and AI assistants relay)?* | PAIRED | 0–1 |
| **PCC**: Persuasion Cue Coverage | *Does the content give reasons to buy?* | STATE | 0–100 |
| **EVG**: Expected Visibility Gain | *How much would enriching this product be worth, before we spend on it?* | PREDICTIVE | 0–1 |

Every score reports `pre`, `post`, `delta = post − pre` and the **normalised gain**
`η = delta / (scale − pre)` (Hake's *g*; JSON field `gain`), which is the share
of the remaining headroom that enrichment realised. Scores are reported per item and summarised per run
(mean pre/post/delta, share of items improved).

All of the inputs are **dimensions**: `(key, value)` pairs built from a view's
name, description, brand, attributes, category path, price, image alt-texts
and enrichment sections. Any source can be scored once it can produce
dimensions, including the bare-dimension endpoint, which needs no entity model.

---

## RVI: Retrieval Visibility Index

RVI simulates retrieval over a frozen bank of shopper **intents** (queries with
an audience). The traffic weights follow a Zipf distribution in bank order.
The corpus is every item in the run, so RVI is **competition-aware**: when
your other products get richer content, an un-enriched product loses share.

### The dimension universe

The keys present in both PRE and POST are tier-1. Keys present only in POST
are tier-2. Each tier gets an α budget (0.5 / 0.5 by default), which is
spread evenly over its keys.

### The text gate

Every POST chunk passes a quality gate before it can count:

```
σ = u_fact · u_attr · u_query · (1 − u_dup)        kept iff σ ≥ θ (0.35)
```

* `u_fact` measures specificity. Numbers, units and concrete values score up;
  puffery scores down.
* `u_attr` is 0 for inert values (`n/a`, `none`, `{}`, …).
* `u_query` is how close the chunk is to the nearest intent (cosine / 0.4,
  clipped).
* `u_dup` measures 5-gram overlap with sibling products. Boilerplate that is
  copied across products is dropped.

Dropped chunks are reported with reasons (`low_facticity`, `off_intent`,
`duplicate_of_siblings`, `marked_inert_value`).

### The components

The components are computed over the intents the product is relevant to.
Each is weighted by intent traffic.

| | Component | Definition |
|---|---|---|
| **R** | Ranking | mean NDCG@{1, 3, 10} of the product in the simulated retriever |
| **C** | Coverage | share of intent traffic for which the product reaches the top K\* = 10 |
| **S** | Semantic coverage | soft-min over intents of the best kept-chunk similarity (β = 5) |
| **A** | Attribute completeness | Σ α_k · φ_k over tier-1 and tier-2 keys (φ = 1 if the key is in a kept chunk, 0.7 for structured-only, 0 if absent) |
| **G** | Generative-answer inclusion | cite (top-3) × grounding (query tokens in kept text) × completeness |

### The composite

RVI is a weighted geometric mean, so a product cannot hide a zero in one
component behind strength in another:

```
RVI = exp( Σ_k λ_k · ln c_k  /  Σ_k λ_k ),   λ = {C .30, G .25, R .20, S .15, A .10}
```

For interpretation the components group into three tiers: **data foundation**
(A, S), **local retrieval** (C, R) and **generative answer** (G). Because the
weighted geometric mean is associative, these tier scores are a lossless
regrouping of RVI. The **log-decomposition**
`(λ_k / Σλ) · (ln c_k,post − ln c_k,pre)` attributes ΔRVI to each component.
The corpus roll-up adds a bootstrap CI on mean η and a Wilcoxon signed-rank
test.

### Configuring RVI

| Option (`metrics.rvi.options`) | Effect |
|---|---|
| `intents` | `[[query, audience], …]` is your own intent bank, mined from search logs. **This is the biggest lever on fidelity.** |
| `customer_id`, `llm_id` | select the λ weights from the `WeightConfigStore` (env: `RVI_WEIGHTS__<CUSTOMER>__<LLM>="C=0.4,G=0.2,…"`) |
| `api` | inject a fully configured engine, for example with a sentence-embedding backend |

The default embedder is a deterministic hashed character-4-gram model: it is
offline, reproducible and needs no keys.

---

## QAI: Question Answerability Index

QAI asks whether the page can answer the questions shoppers actually ask.
One weighted synthetic question set `Q` is built per category and used for
both PRE and POST:

```
QAI(p) = Σ_q w_q · ans(q, evidence(p))
AQR(p) = Σ_q w_q · 1[ans(q, evidence(p)) ≥ τ]        τ = 0.6  (answerable-question rate)
```

| Pluggable part | Default | Alternatives |
|---|---|---|
| Question source | offline template bank driven by category and `tags` | `generate_questions(criteria, llm)` with any llama-index LLM (`[llm]` extra) |
| `ans(q, evidence)` | embedding grounding: max cosine over evidence units | NLI cross-encoder entailment; LLM judge |

The roll-up reports the top "unlocked" questions per product, meaning the
questions with the largest gain in `ans`. It also reports the mean lift with a
bootstrap CI and a Wilcoxon p-value.

Options: `tags` (question topics, default `material, care, fit, use case,
sustainability`), `n_questions`, `criteria`, `scorer`, `llm`, `tau`, `api`.

---

## PCC: Persuasion Cue Coverage

PCC routes content into four **persuasion tiers**. A dimension feeds a tier
when one of the tier's keywords is a case-insensitive substring of its key, or
when it is routed explicitly with `section_tiers`.

| Tier | Default weight | Sample keywords |
|---|---|---|
| descriptive | 0.30 | material, color, dimension, care, specification, features |
| visual | 0.22 | image, alt, video |
| brand | 0.28 | brand, heritage & craftsmanship, lifestyle, story |
| authority | 0.20 | review, faq, certification, editorial, earned media |

Each tier's activation saturates with both the number of inputs and the amount
of text:

```
a(tier) = 0.6 · (1 − e^(−n/3)) + 0.4 · (1 − e^(−words/60))
```

An **availability gate** spreads a missing tier's weight over the tiers that
have inputs. A catalog without reviews is therefore not penalised for
something it cannot have:

```
PCC = 100 · Σ_{t present} (w_t / Σ_{present} w) · a(t)
```

Options:
* `tiers` is `{tier: {"weight": w, "keywords": [...]}}`. It replaces the whole
  taxonomy.
* `weights` is `{tier: w}`.
* `section_tiers` is `{section_code: tier}`.

The detail output lists per-tier activation, the missing tiers and the
unmapped dimensions.

---

## EVG: Expected Visibility Gain

EVG forecasts **from raw data alone** how much RVI enrichment would add. You
can use it to prioritise which products to enrich first.

```
EVG(p)        = η̂(x_p) · max(C(seg) − RVI_pre(p), 0)
RVI_post_hat  = RVI_pre + EVG
```

* **RVI_pre** is the observed RVI-pre of the same run when RVI is also
  selected (EVG `uses` RVI). Otherwise it is a cold-start estimate from
  weighted field completeness and title richness.
* **C(seg)** is the attainable ceiling per segment (category). By default it
  is 1.0. Pass `ceilings`, for example the 90th percentile of realised
  RVI-post among enriched peers (`segment_ceilings()`).
* **η̂**, the capture fraction, has two routes:
  * Route A (cold start) uses `1 − weighted completeness`.
  * Route B uses a learned uplift model (`CaptureModel`, gradient boosting,
    `[ml]` extra). It is trained on products that were already enriched, with
    covariates such as RVI components, completeness, fill rate, name richness,
    token entropy and embedding isolation.

Action tiers: EVG ≥ 0.15 means **enrich first**, ≥ 0.05 means **moderate**,
and anything lower means **deprioritise**. When the run also has an observed
POST, EVG is **back-tested**: the realised lift and the forecast error are
reported next to the forecast.

Options: `field_weights` (`{field: weight}` for your catalog's fields),
`ceilings`, `capture`, `use_observed_rvi`.

---

## Reading results responsibly

* RVI and QAI are **paired**. Compare PRE and POST from the *same run*. With a
  single phase they run self-paired and are flagged `SELF_PAIRED`; those
  values are not comparable with paired ones.
* RVI is corpus-relative. Score a representative set of products together,
  not one product alone.
* The defaults are generic starting points. Calibrate the intents, the tier
  keywords and the field weights to your catalog through the ingest profile.

---

## Naming

The names say what each score measures and what kind of quantity it is. They
were chosen in 2.1; the earlier names are kept as deprecated aliases.

| Score | Why this name |
|---|---|
| **Retrieval Visibility Index** | It is a retrieval measure (NDCG, top-k coverage, generative-answer inclusion) aggregated into a bounded composite. That makes it an *index* of how visible the product is to retrieval, not a claim about "searchability" in general. |
| **Question Answerability Index** | Shoppers' questions are the unit of measurement; the score is the weighted share answered from page evidence, the same construct as answerability in question-answering research. |
| **Persuasion Cue Coverage** | It counts the *presence* of the cues that persuasion research identifies (argument quality and peripheral cues in the Elaboration Likelihood Model; authority and social proof in Cialdini's principles). It measures coverage of cues, not persuasion achieved, and the name does not overclaim. |
| **Expected Visibility Gain** | It is a forecast (an expectation) of the RVI gain enrichment would capture: `η̂ · max(C − RVI_pre, 0)`. "Headroom" described only the second factor. |
| **Normalised gain** η | The quantity `(post − pre)/(scale − pre)` is Hake's normalised gain *g* (Hake 1998), long used to compare pre/post improvement across groups with different starting points. |
| **Listing Eligibility Gate** | Stage 0 is binary: it decides whether a listing may be served at all, so it is a gate, not a score. |

### Legacy aliases (removed in 3.0)

| Old | New | Where |
|---|---|---|
| `pss` / PSS, Product Searchability Score | `rvi` / RVI | metric key, config, profiles, requests |
| `pas` / PAS, Product Answerability Score | `qai` / QAI | metric key, config, profiles, requests |
| `pps` / PPS, Product Persuasion Score | `pcc` / PCC | metric key, config, profiles, requests |
| `ehs` / EHS, Enrichment Headroom Score | `evg` / EVG | metric key, config, profiles, requests |
| `use_observed_pss` | `use_observed_rvi` | EVG option |
| `PSS_WEIGHTS__<CUSTOMER>__<LLM>` | `RVI_WEIGHTS__<CUSTOMER>__<LLM>` | environment; the new prefix wins on conflict |
| `commerce_scoring.algorithms.{pss,pas,pas_questions,pas_scorers,pps,ehs}` | `…{rvi,qai,qai_questions,qai_scorers,pcc,evg}` | import paths; old names such as `PSSEngine` forward to `RVIEngine` |
| `commerce_scoring.scoring.adapters.{pss,pas,pps,ehs}` | `…{rvi,qai,pcc,evg}` | import paths |
| `eta` (score row) | `gain` | JSON output; both are emitted during the deprecation window |

Every alias emits a `DeprecationWarning`. Reports always use the new keys, so
an old request returns the same numbers under the new names.
