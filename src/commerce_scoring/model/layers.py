"""Layer vocabulary shared by every facet that can be enriched.

The model never overwrites customer data. Every enrichable fact therefore
records *which layer* it belongs to and, for the ENRICHED layer, *how far it got
through review*. These enums are the shared vocabulary of the layered facets
 — attribute values, texts, classifications, media alt-texts and content
blocks.
"""
from __future__ import annotations

from enum import Enum


class Layer(str, Enum):
    SOURCE = "SOURCE"           # as received from the customer feed; immutable
    ENRICHED = "ENRICHED"       # written by an EnrichmentActivity


class ReviewState(str, Enum):
    PROPOSED = "PROPOSED"       # written by enrichment, not yet reviewed
    ACCEPTED = "ACCEPTED"       # accepted (accept ≠ publish)
    REJECTED = "REJECTED"


class Origin(str, Enum):
    """Provenance origin."""
    CUSTOMER = "CUSTOMER"
    ENRICHED = "ENRICHED"
    DEFAULTED = "DEFAULTED"


class Ownership(str, Enum):
    """Default owner of a field for three-way merge."""
    CUSTOMER_OWNED = "CUSTOMER_OWNED"
    ENRICHMENT_OWNED = "ENRICHMENT_OWNED"
    CONTESTED = "CONTESTED"


class EnrichmentState(str, Enum):
    """Derived per item from its ENRICHED rows. Never stored."""
    NOT_ENRICHED = "NOT_ENRICHED"           # no ENRICHED rows
    PROPOSED = "PROPOSED"                   # ENRICHED rows exist, none accepted
    PARTIALLY_ACCEPTED = "PARTIALLY_ACCEPTED"
    ACCEPTED = "ACCEPTED"                   # every non-rejected ENRICHED row accepted
