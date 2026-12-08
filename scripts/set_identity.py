#!/usr/bin/env python3
"""Replace every placeholder in one pass, before the first public push.

    python3 scripts/set_identity.py \
        --org    my-github-org \
        --email  hello@example.org \
        --author "Author Name"

Run it from the repository root. It rewrites `your-org`, the two
`@your-org.example` contact addresses and the `AUTHOR_NAME` markers in
CITATION.cff, AUTHORS and NOTICE. Idempotent: running it twice changes
nothing the second time.

Use --check to list what is still unreplaced without writing anything; CI
calls it that way so a placeholder can never reach a release.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

SKIP_DIRS = {".git", "__pycache__", ".ruff_cache", ".pytest_cache", "dist", "build",
             ".venv", "venv", ".eggs"}
TEXT_SUFFIXES = {".py", ".md", ".toml", ".yml", ".yaml", ".json", ".cff", ".txt",
                 ".cfg", ".ini", ""}
PLACEHOLDERS = ("your-org", "AUTHOR_NAME", "AUTHOR_EMAIL")


def text_files(root: pathlib.Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if path.name == "LICENSE":          # don't touch the Apache text
            continue
        if path.resolve() == pathlib.Path(__file__).resolve():
            continue
        yield path


def find_remaining(root: pathlib.Path):
    hits = []
    for path in text_files(root):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(lines, 1):
            for token in PLACEHOLDERS:
                if token in line:
                    hits.append(f"{path.relative_to(root)}:{n}: {line.strip()[:90]}")
                    break
    return hits


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--org", help="GitHub organisation or user that will own the repo")
    ap.add_argument("--email", help="public contact address for conduct and security reports")
    ap.add_argument("--author", help="copyright holder, as it should appear")
    ap.add_argument("--check", action="store_true",
                    help="report unreplaced placeholders and exit non-zero; writes nothing")
    args = ap.parse_args(argv)

    root = pathlib.Path(__file__).resolve().parent.parent

    if args.check:
        hits = find_remaining(root)
        if hits:
            print(f"{len(hits)} unreplaced placeholder(s):", file=sys.stderr)
            for h in hits:
                print("  " + h, file=sys.stderr)
            print("\nrun: python3 scripts/set_identity.py --org ORG --email EMAIL "
                  "--author 'NAME'", file=sys.stderr)
            return 1
        print("no placeholders remain")
        return 0

    if not (args.org and args.email and args.author):
        ap.error("--org, --email and --author are all required (or use --check)")

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", args.org):
        ap.error(f"{args.org!r} is not a valid GitHub org or user name")
    if "@" not in args.email or " " in args.email:
        ap.error(f"{args.email!r} does not look like an email address")

    # Longest first, so the bare token never eats a longer one.
    swaps = [
        ("conduct@your-org.example", args.email),
        ("security@your-org.example", args.email),
        ("AUTHOR_EMAIL", args.email),
        ("AUTHOR_NAME", args.author),
        ("your-org", args.org),
    ]

    changed = 0
    for path in text_files(root):
        try:
            before = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        after = before
        for old, new in swaps:
            after = after.replace(old, new)
        if after != before:
            path.write_text(after, encoding="utf-8")
            print(f"  updated {path.relative_to(root)}")
            changed += 1

    print(f"\n{changed} file(s) updated.")
    remaining = find_remaining(root)
    if remaining:
        print(f"warning: {len(remaining)} placeholder(s) still present:", file=sys.stderr)
        for h in remaining:
            print("  " + h, file=sys.stderr)
        return 1
    print("no placeholders remain")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
