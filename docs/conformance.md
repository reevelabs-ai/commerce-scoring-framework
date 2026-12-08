# Conformance

What an independent implementation must do to claim conformance, so that
"we check eligibility" becomes verifiable rather than promotional.

Applies to **Stage 0** only. Stage 1 (the four scores) has no conformance
level yet, and will not have one until the validation harness exists — see
`docs/scores.md` and the roadmap.

## Stage 0 Conformant

An implementation is **Stage 0 Conformant, v1** when all of the following hold.

1. **Completeness.** Every disqualifying rule in
   [`eligibility.md`](eligibility.md) §4 is implemented.
2. **Fixture agreement.** Against the fixtures in `tests/data/feeds/`:
   * `valid/` and `edge/` — every product eligible;
   * `invalid/` — every product ineligible, each reporting the one rule code
     named in its `id` and no other disqualifying code;
   * `mixed/` — exactly 6 of 48 ineligible, across six distinct rule codes,
     and the TSV form reaching the same verdict per row as the XML;
     * `require-gtin/` — eligible by default, and ineligible reporting
     `GTIN_MISSING` when the implementation is asked to require a GTIN.
3. **Code stability.** Rule codes are emitted exactly as spelled in the
   specification. Additional codes MAY be emitted but MUST carry a vendor
   prefix (`ACME_`) so they cannot be mistaken for specification codes.
4. **Binary determination.** No product-level Stage 0 result is expressed as a
   score, grade or percentage.
5. **Traceability.** Each implemented rule is traceable to the primary source
   named in `rules/`.

## Stage 0 Conformant with Extensions

As above, plus additional disqualifying rules. An implementation making this
claim MUST publish those rules and their primary sources, so that a difference
in results between two conformant implementations is explainable.

## Claiming it

Open a pull request adding a row below, with the output of the fixture runs.
Claims are listed on the evidence submitted. This project does not operate a
certification programme and does not audit implementations.

| Implementation | Level | Version | Evidence |
| --- | --- | --- | --- |
| `commerce_scoring.eligibility` (this repository) | Stage 0 Conformant | v1 | CI, every commit |

## Versioning

A new disqualifying rule is a minor version. A change to an existing rule's
code, or to the determination it produces on a previously conformant input, is
a major version. The fixtures are the contract: a change that alters fixture
results is breaking by definition.

## Trademark

A conformance claim may describe an implementation as conforming to the
Commerce Scoring Framework. It may not use the project name or marks as a
product name, or in a way suggesting endorsement or certification by this
project.
