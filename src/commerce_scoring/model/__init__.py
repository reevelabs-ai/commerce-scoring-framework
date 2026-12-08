"""Catalog entity model with layered (SOURCE / ENRICHED) facets.

Two-layer by construction: every enrichable facet keeps the customer's SOURCE
data untouched next to the ENRICHED proposals, so any consumer can ask for the
*unenriched* view, the *effective* (accepted) view or the *candidate* view of an
item and get a frozen, hashed ``EnrichmentSnapshot`` of it. The model has no
dependency on scoring; ``commerce_scoring.scoring`` reads snapshots and writes
``ScoreRun``/``ScoreResult`` records back through the repository.
"""
from .dictionary import (
                         AllowedValue,
                         AttributeDictionary,
                         AttributeFamily,
                         AttributeGroup,
                         AttributeGroupMember,
                         BusinessAttribute,
                         ContentSectionType,
                         ValueDomain,
)
from .item import (
                         BusinessAttributeValue,
                         CatalogItem,
                         CatalogItemHeader,
                         ClassificationAssignment,
                         ClassificationSource,
                         ContentBlock,
                         ContentFact,
                         ItemIdentifier,
                         ItemText,
                         ItemType,
                         MediaAltText,
                         MediaAsset,
                         Offering,
                         OfferingPrice,
                         TextField,
                         section_code,
)
from .layers import EnrichmentState, Layer, Origin, Ownership, ReviewState
from .provenance import (
                         ActivityKind,
                         ActivityStatus,
                         EnrichmentActivity,
                         IngestionRecord,
                         Provenance,
                         new_id,
)
from .repository import CatalogRepository, InMemoryCatalogRepository
from .scores import ScoreMetric, ScorePhase, ScoreResult, ScoreRun
from .values import *  # noqa: F401,F403
from .views import (
                         CANDIDATE,
                         EFFECTIVE,
                         SOURCE_ONLY,
                         EnrichmentSnapshot,
                         ItemView,
                         ResolvedAttribute,
                         ResolvedBlock,
                         ResolvedClassification,
                         ResolvedMedia,
                         SnapshotPhase,
                         ViewPolicy,
                         resolve_view,
                         take_snapshot,
)

