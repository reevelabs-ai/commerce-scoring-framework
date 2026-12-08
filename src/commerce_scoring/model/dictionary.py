"""Attribute dictionary plus the content-section dictionary.

The BusinessAttribute dictionary stays *governed*: enrichment may write values
for existing attributes but never invents attributes. Free-form enrichment
output (an LLM's bullet keys) lands in ContentBlock facts instead, keyed by a
governed ContentSectionType. A MappingSpec can later promote a fact to a real
attribute.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, Optional, Tuple

from .layers import Ownership
from .values import DataType


@dataclass(frozen=True)
class BusinessAttribute:
    attribute_id: str
    code: str                                   # machine name, e.g. "material"
    data_type: DataType
    labels: Tuple[Tuple[str, str], ...] = ()    # (locale, label)
    ownership: Ownership = Ownership.CONTESTED
    enrichable: bool = True
    index_contributor: bool = True
    min_cardinality: int = 0
    max_cardinality: Optional[int] = 1          # None = unbounded ("*")
    is_localizable: bool = False
    is_scopable: bool = False
    value_domain_id: Optional[str] = None
    default_unit: Optional[str] = None
    external_dictionary_refs: Tuple[str, ...] = ()

    def label(self, locale: str = "en") -> str:
        return dict(self.labels).get(locale, self.code)


@dataclass(frozen=True)
class AllowedValue:
    code: str
    labels: Tuple[Tuple[str, str], ...] = ()
    deprecated: bool = False


@dataclass(frozen=True)
class ValueDomain:
    domain_id: str
    code: str
    values: Tuple[AllowedValue, ...] = ()


@dataclass(frozen=True)
class AttributeGroupMember:
    attribute_id: str
    mandatory: bool = False
    order: int = 0


@dataclass(frozen=True)
class AttributeGroup:
    group_id: str
    code: str
    members: Tuple[AttributeGroupMember, ...] = ()


@dataclass(frozen=True)
class AttributeFamily:
    family_id: str
    code: str
    group_ids: Tuple[str, ...] = ()
    label_attribute: Optional[str] = None
    main_image_attribute: Optional[str] = None


@dataclass(frozen=True)
class ContentSectionType:
    """Governed type of an enrichment-only narrative block.

    ``code`` is the stable slug (``material_construction``); ``label`` is the
    display heading. ``aliases`` lets several upstream headings map to one type
    (e.g. two LLM prompts that emit "FAQ" and "FAQ & CONVERSATIONAL Q&A").
    """
    code: str
    label: str
    description: str = ""
    aliases: Tuple[str, ...] = ()


@dataclass
class AttributeDictionary:
    """Tenant-scoped dictionary: attributes, value domains, families, section types."""
    attributes: Dict[str, BusinessAttribute] = field(default_factory=dict)        # by id
    value_domains: Dict[str, ValueDomain] = field(default_factory=dict)
    groups: Dict[str, AttributeGroup] = field(default_factory=dict)
    families: Dict[str, AttributeFamily] = field(default_factory=dict)
    section_types: Dict[str, ContentSectionType] = field(default_factory=dict)    # by code

    def add(self, attr: BusinessAttribute) -> BusinessAttribute:
        self.attributes[attr.attribute_id] = attr
        return attr

    def add_section_type(self, st: ContentSectionType) -> ContentSectionType:
        return self.section_types.setdefault(st.code, st)

    def by_code(self, code: str) -> Optional[BusinessAttribute]:
        for a in self.attributes.values():
            if a.code == code:
                return a
        return None

    def get(self, attribute_id: str) -> BusinessAttribute:
        return self.attributes[attribute_id]

    def section_type_for(self, heading: str) -> Optional[ContentSectionType]:
        """Resolve an upstream heading to a governed section type (code, label or alias)."""
        from .item import section_code
        code = section_code(heading)
        if code in self.section_types:
            return self.section_types[code]
        h = heading.strip().lower()
        for st in self.section_types.values():
            if h == st.label.lower() or h in (a.lower() for a in st.aliases):
                return st
        return None

    def codes(self) -> Iterable[str]:
        return (a.code for a in self.attributes.values())
