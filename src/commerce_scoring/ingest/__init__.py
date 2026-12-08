"""Config-driven ingestion: any catalog feed -> SOURCE layer, any enrichment -> ENRICHED.

Nothing here knows about a particular retailer. A catalog is described by
data, not code:

* ``CatalogSchema``   — tenant, taxonomy and the attribute dictionary;
* item / enrichment **documents** — plain JSON-able dicts (see ``documents``);
* ``TabularMapping``  — maps the columns of a CSV feed onto item documents;
* ``MarkdownMapping`` — maps enriched markdown files onto enrichment documents;
* ``IngestProfile``   — bundles all of the above in one JSON file.
"""
from .documents import DocumentLoader, load_documents
from .markdown import MarkdownMapping, parse_enriched_markdown
from .profile import IngestProfile, load_catalog_files
from .schema import AttributeSpec, CatalogSchema
from .tabular import TabularMapping

__all__ = ["AttributeSpec", "CatalogSchema", "DocumentLoader", "load_documents",
           "TabularMapping", "MarkdownMapping", "parse_enriched_markdown",
           "IngestProfile", "load_catalog_files"]
