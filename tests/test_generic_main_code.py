"""Guard: nothing machine-specific leaks into shipped code.

The library, examples and docs must be reproducible on any machine. A path
that only exists on the author's laptop is the usual way that stops being
true, and it is invisible in review because the tests still pass locally.
"""
import os
import re

SHIPPED = ("src", "examples", "docs", "README.md")
TEXT_EXT = (".py", ".md", ".json", ".csv", ".toml", ".txt", ".yml", ".yaml", ".html", ".cfg")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _shipped_files():
    for entry in SHIPPED:
        path = os.path.join(ROOT, entry)
        if os.path.isfile(path):
            yield path
        for base, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                if f.endswith(TEXT_EXT):
                    yield os.path.join(base, f)


def _offenders(pattern):
    rx = re.compile(pattern, re.IGNORECASE)
    hits = []
    for path in _shipped_files():
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f, 1):
                if rx.search(line):
                    hits.append(f"{os.path.relpath(path, ROOT)}:{n}: {line.strip()[:100]}")
    return hits


def test_no_machine_local_paths():
    hits = _offenders(r"(/Users/|/home/[a-z]|C:\\\\Users)")
    assert not hits, "machine-local paths in shipped code:\n" + "\n".join(hits)
