# Stage 0 — the Listing Eligibility Gate

The key words MUST, MUST NOT, SHOULD and MAY are to be interpreted as
described in RFC 2119.

> **A note on the word "layer".** This codebase uses `Layer` for `SOURCE`
> versus `ENRICHED` — provenance. The architecture below therefore says
> **stage**, so the two never collide.

## 1. Scope

Stage 0 determines whether a product listing is **eligible to be served**. It
does not assess quality, relevance or persuasiveness.

A product is eligible when it violates no disqualifying rule. Eligibility is
binary. An implementation MUST NOT express a Stage 0 result as a score, a
percentage or a grade at the product level.

## 2. Why it is not a metric

The metric contract in `commerce_scoring.scoring.metric` is score-shaped:
`ItemScore` carries `pre`, `post`, `predicted_post`, `delta`, `eta` and
`scale`, and the corpus roll-up takes means over them. That is correct for
RVI, QAI, PCC and EVG, and wrong for eligibility.

A disqualifying constraint cannot take part in a compensatory aggregation. A
product with excellent content and a malformed GTIN would score well while
being unable to appear at all, so the composite would be measuring a
counterfactual. Expressing the gate as 1.0 / 0.0 would also make a mean of it
meaningful-looking and meaningless.

Stage 0 is therefore a **pre-filter**, not a registered metric. A product that
fails it SHOULD NOT be passed to the scoring engine.

## 3. What a rule must satisfy

Every Stage 0 rule MUST:

1. **Cite a primary source** — a platform specification or an issuing-body
   standard. Observed behaviour and community wisdom are good evidence for
   proposing a rule, but are not a source for one.
2. **Be deterministic** — checkable with arithmetic, string comparison or
   schema validation. A rule needing a model call, a network request or a
   judgement call MUST NOT be a Stage 0 rule.
3. **Be disqualifying** — failure must prevent the product serving. A rule
   that degrades visibility without preventing it belongs in Stage 1.
4. **Carry a stable code** — uppercase snake case, stable within a major
   version.
5. **Ship with fixtures** — one product that fails it, one that passes.

Informative rules MAY be included with severity `warning`. A warning MUST NOT
affect the eligible/ineligible determination.

## 4. Normative rules

### 4.1 Required attributes

Non-empty values for `id`, `title`, `description`, `link`, `image_link`,
`availability`, `price`. → `REQUIRED_ATTRIBUTE_MISSING`

### 4.2 Availability

One of `in_stock`, `out_of_stock`, `preorder`, `backorder`. Comparison MUST be
case-insensitive; an implementation SHOULD normalise a space to an underscore
first. → `AVAILABILITY_INVALID`

### 4.3 Price

A positive numeric amount and a three-letter ISO 4217 currency code.
→ `PRICE_NO_CURRENCY`, `PRICE_UNPARSEABLE`, `PRICE_NOT_POSITIVE`,
`PRICE_CURRENCY_INVALID`

### 4.4 URLs

`link` and `image_link` MUST be absolute, with an `http` or `https` scheme.
→ `URL_NOT_ABSOLUTE`

### 4.5 GTIN

Where present, a GTIN MUST satisfy all of the following. Where absent, an
implementation MUST treat it as a failure only when the caller asks
(`--require-gtin`): the attribute is conditionally required, not universally
required.

**Length** — 8, 12, 13 or 14 digits after stripping spaces and hyphens.
→ `GTIN_BAD_LENGTH`; non-digits after stripping → `GTIN_NOT_NUMERIC`

**Check digit** — let the body be the GTIN without its final digit. Weight
each digit alternately by 3 and 1, beginning with 3 at the rightmost digit of
the body, and sum. The check digit is `(10 - (sum mod 10)) mod 10` and MUST
equal the final digit. → `GTIN_CHECK_DIGIT`

**Prefix** — evaluated on the 13-digit form. Shorter GTINs MUST be left-padded
with zeroes. A GTIN-14 carries a packaging indicator in position 1, so its
trade-item prefix MUST be read from position 2.

* Restricted circulation — `02`, `04`, `2` → `GTIN_RESTRICTED_PREFIX`
* Coupon / common currency — `05`, `98`, `99` → `GTIN_COUPON_PREFIX`

## 5. Interfaces

```sh
csf gate feed.xml                      # table
csf gate feed.xml --format json        # machine-readable
csf gate feed.xml --quiet              # one line, for CI logs
csf gate feed.xml --require-gtin
csf gate feed.xml --fail-under 15      # tolerate up to 15% ineligible
```

```python
from commerce_scoring.eligibility import evaluate_all, read

summary = evaluate_all(read("feed.xml"))
```

**Exit codes.** `0` pass · `2` invalid input · `4` gate failed. Note that `4`
rather than `1` is deliberate: `1` is reserved across this CLI for an
unexpected error, and a CI step must be able to tell a failing gate from a
crashing one.

**`--fail-under` exists for adoption.** Most catalogs fail something on the
first run, and a gate that breaks the build on day one is removed on day one.
Set a threshold you can meet and ratchet it down. The comparison is strictly
greater-than, so `--fail-under 0` means "tolerate nothing".

## 6. Dependencies

Stage 0 is arithmetic and string comparison. `commerce_scoring.eligibility`
MUST NOT import numpy or scipy, directly or transitively, and
`tests/test_eligibility.py` enforces this in a subprocess. The gate therefore
runs with no scientific stack installed, which is the point: it can be offered
unmetered, with nothing to configure.

## 7. Out of scope

Platform policy beyond the data specification (restricted products, trademark
policy), content quality, image quality beyond URL validity, and anything
needing retrieval or a model. Several of those are legitimate checks. None is
deterministic from the feed alone, which is the Stage 0 test.
