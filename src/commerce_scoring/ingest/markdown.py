"""Enriched markdown files -> enrichment documents.

Many enrichment pipelines (LLM or human) emit one markdown file per product:
YAML-style frontmatter plus ``## Section`` headings. The parser understands

* frontmatter ``key: value`` pairs and ``key:`` followed by ``  - item`` lists;
* ``## Heading`` sections;
* ``- **Key**: value`` bullets, with indented ``  - sub_key: value`` sub-bullets
  kept as the fact's ``extras``;
* markdown tables (the header row and the ``|---|`` separator are skipped; the
  first cell becomes the fact key);
* any other non-empty line as a ``_text`` fact.

``MarkdownMapping`` says which frontmatter fields carry the item key, model,
timestamp, name, category and attribute proposals, and which section (if any)
holds image alt-texts. Every field name is configurable.
"""
from __future__ import annotations

import os
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

from ..model import ContentFact, section_code

_H2 = re.compile(r"^##\s+(.+?)\s*$")
_BULLET = re.compile(r"^[-*]\s+\*\*(.+?)\*\*:?\s*:?\s*(.*)$")
_SUB = re.compile(r"^\s+[-*]\s+([A-Za-z0-9_]+):\s*(.*)$")
_FM_KV = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*):\s*"?(.*?)"?\s*$')
_FM_LIST = re.compile(r"^\s+-\s+(.*)$")
_TABLE_SEP = re.compile(r"^\|?\s*:?-{2,}")


def parse_enriched_markdown(text: str) -> Tuple[dict, "OrderedDict[str, List[ContentFact]]"]:
    """``(frontmatter, {heading: [ContentFact]})`` from markdown text."""
    fm: dict = {}
    sections: "OrderedDict[str, List[ContentFact]]" = OrderedDict()
    cur: Optional[str] = None
    in_fm, fm_done, last_key = False, False, None
    table_row = 0                      # rows seen in the current table
    for line in text.splitlines():
        s = line.rstrip("\n")
        if s.strip() == "---" and not fm_done and (in_fm or not sections):
            in_fm = not in_fm
            fm_done = not in_fm
            continue
        if in_fm:
            m = _FM_LIST.match(s)
            if m and last_key:
                if not isinstance(fm.get(last_key), list):
                    fm[last_key] = []
                fm[last_key].append(m.group(1).strip().strip('"'))
                continue
            m = _FM_KV.match(s.strip())
            if m:
                last_key = m.group(1)
                fm[last_key] = m.group(2)
            continue
        h = _H2.match(s)
        if h:
            cur = h.group(1)
            sections.setdefault(cur, [])
            table_row = 0
            continue
        if cur is None or not s.strip():
            table_row = 0
            continue
        facts = sections[cur]
        if s.lstrip().startswith("|"):
            body = s.strip().strip("|")
            if _TABLE_SEP.match(body.strip()) and set(body) <= set("-:| "):
                if table_row == 1 and facts:      # the row above was the header
                    facts.pop()
                table_row += 1
                continue
            cells = [c.strip() for c in body.split("|")]
            table_row += 1
            if cells and cells[0]:
                facts.append(ContentFact(cells[0], " | ".join(cells[1:])))
            continue
        table_row = 0
        m = _BULLET.match(s)
        if m:
            facts.append(ContentFact(m.group(1).strip().rstrip(":"), m.group(2).strip()))
            continue
        m = _SUB.match(s)
        if m and facts:
            last = facts[-1]
            facts[-1] = ContentFact(last.key, last.value,
                                    last.extras + ((m.group(1), m.group(2).strip()),))
            continue
        facts.append(ContentFact("_text", s.strip()))
    return fm, sections


@dataclass
class MarkdownMapping:
    key_field: str = "url"
    model_field: str = "model"
    timestamp_field: str = "enriched_at"
    name_field: Optional[str] = "name"
    description_field: Optional[str] = None
    category_field: Optional[str] = "category"
    category_separator: str = ">"
    attribute_fields: Tuple[str, ...] = ()
    alt_text_section: Optional[str] = "image_alt_texts"    # section code
    alt_text_prefix: str = "alt_text_img_"                 # fact key -> role suffix
    alt_text_url_extra: str = "image_url"
    extension: str = ".md"
    skip_sections: Tuple[str, ...] = field(default_factory=tuple)   # section codes

    @classmethod
    def from_dict(cls, doc: Optional[dict]) -> "MarkdownMapping":
        doc = dict(doc or {})
        for k in ("attribute_fields", "skip_sections"):
            if k in doc:
                doc[k] = tuple(doc[k])
        return cls(**doc)

    # ------------------------------------------------------------------ files
    def index(self, directory: str) -> Dict[str, str]:
        """``{item key: path}`` reading only the frontmatter of each file."""
        idx: Dict[str, str] = {}
        prefix = self.key_field + ":"
        for name in sorted(os.listdir(directory)):
            if not name.endswith(self.extension):
                continue
            p = os.path.join(directory, name)
            with open(p, encoding="utf-8") as f:
                for i, line in enumerate(f):
                    if line.startswith(prefix):
                        idx[line.split(":", 1)[1].strip().strip('"')] = p
                        break
                    if i > 60:
                        break
        return idx

    def read(self, path: str) -> dict:
        with open(path, encoding="utf-8") as f:
            return self.document(f.read())

    def documents(self, paths: Iterable[str]) -> List[dict]:
        return [self.read(p) for p in paths]

    # ------------------------------------------------------------------ text -> doc
    def document(self, text: str) -> dict:
        fm, sections = parse_enriched_markdown(text)

        def fm_str(name: Optional[str]) -> Optional[str]:
            v = fm.get(name) if name else None
            return v.strip() if isinstance(v, str) and v.strip() else None

        doc: dict = {"key": fm_str(self.key_field) or "", "model": fm_str(self.model_field),
                     "enriched_at": fm_str(self.timestamp_field)}
        if fm_str(self.name_field):
            doc["name"] = fm_str(self.name_field)
        if fm_str(self.description_field):
            doc["description"] = fm_str(self.description_field)
        cat = fm_str(self.category_field)
        if cat:
            doc["category"] = [p.strip() for p in cat.split(self.category_separator)
                               if p.strip()]
        attrs = {a: fm[a] for a in self.attribute_fields if fm.get(a) not in (None, "")}
        if attrs:
            doc["attributes"] = attrs

        doc["sections"], doc["alt_texts"] = [], []
        for heading, facts in sections.items():
            code = section_code(heading)
            if code in self.skip_sections:
                continue
            if self.alt_text_section and code == self.alt_text_section:
                doc["alt_texts"].extend(self._alts(facts))
                continue
            doc["sections"].append({
                "heading": heading, "code": code,
                "facts": [{"key": f.key, "value": f.value, "extras": dict(f.extras)}
                          for f in facts]})
        return doc

    def _alts(self, facts: List[ContentFact]) -> List[dict]:
        out = []
        for f in facts:
            if not f.key.startswith(self.alt_text_prefix) or not f.value:
                continue                   # e.g. audit scores living in the same section
            out.append({"id": f.key, "role": f.key[len(self.alt_text_prefix):].upper(),
                        "text": f.value, "image_url": dict(f.extras).get(self.alt_text_url_extra)})
        return out
