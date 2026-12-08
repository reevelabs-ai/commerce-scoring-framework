# Governance

## Current structure

Maintained by the people listed in [MAINTAINERS](MAINTAINERS), who decide what
is merged and what is released.

Benevolent-dictator governance is normal at this stage. It is written down
because the alternative — leaving it unstated — makes it unreasonable to ask
anyone to spend a week writing a rule without knowing who decides whether it
lands.

## How decisions are made

**Stage 0 rules.** A rule with a primary source, disqualifying behaviour and
isolating fixtures is merged. A rule missing any of the three is not, and the
review says which. This is deliberately mechanical so contributors can predict
the outcome before they start. See [docs/eligibility.md](docs/eligibility.md) §3.

**Metrics.** A new metric is additive and lands on its own merits. Changing the
behaviour of RVI, QAI, PCC or EVG on existing data is a breaking change and
needs an issue first, because downstream users compare runs over time.

**Specification changes.** Discussed in an issue before a pull request. Changes
altering what a conformant implementation must do need a version bump under
[docs/conformance.md](docs/conformance.md#versioning).

**Everything else.** Maintainer discretion, in the open, on the issue.

## Response time

Maintainers work on this part-time. Expect an acknowledgement on issues and
pull requests **within two weeks**.

That number is deliberately unambitious. A slow commitment that is kept is
worth more to a contributor deciding whether to invest a week than a fast one
that is missed.

## Moving to a committee

This project commits to multi-stakeholder governance when either:

1. a second independent implementation claims Stage 0 conformance, or
2. five contributors outside the maintainer set have had changes merged.

At that point the maintainers will publish a proposal for a technical steering
committee including at least one seat for an independent implementer, and will
adopt it within 60 days.

The trigger is published before it is reached on purpose. A framework other
vendors are expected to implement needs a credible path out of single-vendor
control, and a commitment made in advance is worth more than one extracted
under pressure later.

## Releases

Semantic versioning, qualified by
[docs/conformance.md](docs/conformance.md#versioning). The fixtures are the
contract.
