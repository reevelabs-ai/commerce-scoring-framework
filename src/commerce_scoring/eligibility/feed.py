"""Feed parsing for Google Shopping RSS 2.0 and delimited text.

Returns a list of plain dicts keyed by Merchant Center attribute name, so
the gate itself never has to know what format the feed arrived in. Adding
a new source format means adding a reader here and nothing else.
"""

from __future__ import annotations

import csv
import xml.etree.ElementTree as ET

GOOGLE_NS = "http://base.google.com/ns/1.0"

# Attributes that RSS may carry either in the Google namespace or as plain
# RSS elements. Google accepts both spellings, so the reader must too.
DUAL_SPELLED = ("title", "description", "link")


def _local(tag: str) -> str:
    """Strip any namespace from an element tag."""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def read_xml(path: str) -> list[dict[str, str]]:
    """Parse a Google Shopping RSS feed into attribute dicts."""
    tree = ET.parse(path)
    root = tree.getroot()

    items = root.findall(".//item")
    if not items:
        # Some feeds use Atom-style <entry> instead.
        items = [e for e in root.iter() if _local(e.tag) == "entry"]

    products: list[dict[str, str]] = []
    for item in items:
        attrs: dict[str, str] = {}
        for child in item:
            name = _local(child.tag)
            text = (child.text or "").strip()
            # A g:-namespaced value wins over a plain RSS one of the same
            # name, because that is the spelling Merchant Center reads.
            namespaced = child.tag.startswith(f"{{{GOOGLE_NS}}}")
            if name in attrs and not namespaced:
                continue
            attrs[name] = text
        products.append(attrs)
    return products


def read_delimited(path: str) -> list[dict[str, str]]:
    """Parse a TSV or CSV feed into attribute dicts."""
    with open(path, newline="", encoding="utf-8-sig") as handle:
        sample = handle.read(8192)
        handle.seek(0)
        delimiter = "\t" if "\t" in sample.splitlines()[0] else ","
        reader = csv.DictReader(handle, delimiter=delimiter)
        return [
            {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            for row in reader
        ]


def read(path: str) -> list[dict[str, str]]:
    """Dispatch on file extension."""
    lowered = path.lower()
    if lowered.endswith((".xml", ".rss")):
        return read_xml(path)
    if lowered.endswith((".tsv", ".csv", ".txt")):
        return read_delimited(path)
    # Fall back to sniffing: XML declarations and root tags start with '<'.
    with open(path, encoding="utf-8-sig") as handle:
        first = handle.read(256).lstrip()
    return read_xml(path) if first.startswith("<") else read_delimited(path)
