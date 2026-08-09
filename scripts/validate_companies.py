#!/usr/bin/env python3
"""Validate companies.yaml structure without touching the network.

Run directly, or import `validate()` from a test:

    python scripts/validate_companies.py
    python scripts/validate_companies.py --strict   # warnings fail too

Errors are things that will break a run or silently scrape the wrong board.
Warnings are things a human should look at but that are sometimes legitimate
— a company genuinely can have two separate job boards.
"""
import argparse
import sys
from collections import Counter, defaultdict
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = REPO_ROOT / 'companies.yaml'

# ATSes identified by a single flat `slug`.
SLUG_ATSES = {'greenhouse', 'lever', 'ashby', 'gem', 'smartrecruiters'}

# ATSes identified by a nested block, mapped to their required keys.
NESTED_ATSES = {
    'workday': ('tenant', 'dc', 'site'),
    'eightfold': ('tenant', 'domain'),
    'phenom': ('host',),
}

# Known-but-unscraped classification. Loaded and skipped by main.py.
DIRECT = 'direct'

KNOWN_ATSES = SLUG_ATSES | set(NESTED_ATSES) | {DIRECT}


def validate(companies) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) as lists of human-readable strings."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(companies, list):
        return [f"top level must be a list, got {type(companies).__name__}"], []
    if not companies:
        return ["companies.yaml is empty"], []

    slug_keys: dict[tuple[str, str], list[str]] = defaultdict(list)

    for i, c in enumerate(companies):
        where = f"entry {i}"
        if not isinstance(c, dict):
            errors.append(f"{where}: must be a mapping, got {type(c).__name__}")
            continue

        name = c.get('name')
        if not name or not isinstance(name, str):
            errors.append(f"{where}: missing or non-string `name`")
            continue
        where = f"{name!r}"

        ats = c.get('ats')
        if not ats or not isinstance(ats, str):
            errors.append(f"{where}: missing or non-string `ats`")
            continue
        if ats not in KNOWN_ATSES:
            errors.append(
                f"{where}: unknown ats {ats!r} "
                f"(expected one of: {', '.join(sorted(KNOWN_ATSES))})"
            )
            continue

        if ats in SLUG_ATSES:
            slug = c.get('slug')
            if not slug or not isinstance(slug, str):
                errors.append(f"{where}: ats {ats!r} requires a non-empty `slug`")
            else:
                if slug != slug.strip():
                    errors.append(f"{where}: slug {slug!r} has leading/trailing whitespace")
                slug_keys[(ats, slug)].append(name)
            if c.get(ats) is not None:
                warnings.append(
                    f"{where}: ats {ats!r} uses a flat `slug`, but a nested "
                    f"`{ats}:` block is also present and will be ignored"
                )

        elif ats in NESTED_ATSES:
            block = c.get(ats)
            if not isinstance(block, dict):
                errors.append(f"{where}: ats {ats!r} requires a nested `{ats}:` block")
            else:
                for key in NESTED_ATSES[ats]:
                    if not block.get(key):
                        errors.append(f"{where}: `{ats}:` block missing required key `{key}`")
            if c.get('slug'):
                warnings.append(
                    f"{where}: ats {ats!r} uses a nested block; the flat "
                    f"`slug` is ignored"
                )

        elif ats == DIRECT:
            if not c.get('url'):
                errors.append(f"{where}: ats 'direct' requires a `url` for reference")

        unresponsive = c.get('unresponsive')
        if unresponsive is not None and not isinstance(unresponsive, bool):
            errors.append(f"{where}: `unresponsive` must be a boolean, got {unresponsive!r}")

    for (ats, slug), names in sorted(slug_keys.items()):
        if len(names) > 1:
            errors.append(
                f"duplicate {ats} slug {slug!r} used by {len(names)} entries: "
                f"{', '.join(names)}"
            )

    # Case-insensitive slug collisions within one ATS. SmartRecruiters slugs
    # are case-insensitive, so these are certainly the same board; for the
    # others they're merely suspicious.
    by_lower: dict[tuple[str, str], set[str]] = defaultdict(set)
    for (ats, slug) in slug_keys:
        by_lower[(ats, slug.lower())].add(slug)
    for (ats, lower), variants in sorted(by_lower.items()):
        if len(variants) > 1:
            msg = f"{ats} slug {lower!r} appears with differing case: {sorted(variants)}"
            (errors if ats == 'smartrecruiters' else warnings).append(msg)

    name_counts = Counter(
        c['name'].strip().lower()
        for c in companies
        if isinstance(c, dict) and isinstance(c.get('name'), str) and c.get('name')
    )
    for name, count in sorted(name_counts.items()):
        if count > 1:
            warnings.append(
                f"name {name!r} appears {count} times — legitimate if the "
                f"company runs separate boards, otherwise a duplicate"
            )

    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', nargs='?', default=DEFAULT_PATH, type=Path)
    parser.add_argument('--strict', action='store_true',
                        help="treat warnings as failures")
    args = parser.parse_args()

    try:
        companies = yaml.safe_load(args.path.read_text())
    except yaml.YAMLError as exc:
        print(f"::error::{args.path} is not valid YAML: {exc}")
        return 1
    except OSError as exc:
        print(f"::error::could not read {args.path}: {exc}")
        return 1

    errors, warnings = validate(companies)
    total = len(companies) if isinstance(companies, list) else 0

    for w in warnings:
        print(f"::warning::{w}")
    for e in errors:
        print(f"::error::{e}")

    print(
        f"\n{total} entries checked — "
        f"{len(errors)} error(s), {len(warnings)} warning(s)"
    )

    if errors or (args.strict and warnings):
        return 1
    print("companies.yaml OK")
    return 0


if __name__ == '__main__':
    sys.exit(main())
