#!/usr/bin/env python3
"""Live-fetch only the companies.yaml entries a PR added or changed.

Used by the companies workflow to tell a reviewer "this slug returned 47
jobs" without scraping all thousand-odd companies on every PR.

    python scripts/check_changed_companies.py --base origin/main

Exits 0 even when a company returns nothing — a dead endpoint is information
for the reviewer, not a reason to block the PR. Exits 1 only if it can't
work out what changed.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# Cap so a PR that reformats the whole file doesn't scrape everything.
MAX_COMPANIES = 25


def entry_key(company: dict) -> str:
    """Stable identity for a company entry, independent of key order."""
    return json.dumps(
        {k: v for k, v in sorted(company.items()) if k != 'unresponsive'},
        sort_keys=True,
    )


def load_ref(ref: str, path: str) -> list[dict] | None:
    """Load companies.yaml as of a git ref. None if it doesn't exist there."""
    try:
        blob = subprocess.run(
            ['git', 'show', f'{ref}:{path}'],
            capture_output=True, text=True, check=True, cwd=REPO_ROOT,
        ).stdout
    except subprocess.CalledProcessError:
        return None
    return yaml.safe_load(blob) or []


def changed_entries(base: list[dict], head: list[dict]) -> list[dict]:
    base_keys = {entry_key(c) for c in base if isinstance(c, dict)}
    return [
        c for c in head
        if isinstance(c, dict) and entry_key(c) not in base_keys
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', default='origin/main',
                        help="git ref to diff against (default: origin/main)")
    parser.add_argument('--path', default='companies.yaml')
    args = parser.parse_args()

    head = yaml.safe_load((REPO_ROOT / args.path).read_text()) or []
    base = load_ref(args.base, args.path)
    if base is None:
        print(f"::error::could not read {args.path} at {args.base}")
        return 1

    changed = changed_entries(base, head)
    if not changed:
        print("No company entries added or changed.")
        return 0

    print(f"{len(changed)} entry/entries added or changed.\n")

    if len(changed) > MAX_COMPANIES:
        print(
            f"::warning::{len(changed)} changed entries exceeds the "
            f"{MAX_COMPANIES} live-check cap — skipping the fetch. "
            f"Verify these manually."
        )
        for c in changed:
            print(f"  - {c.get('name')} ({c.get('ats')})")
        return 0

    import main as pipeline  # imported late: pulls in requests, rich, etc.

    rows = []
    for company in changed:
        name, ats = company.get('name', '?'), company.get('ats', '?')
        fetch = pipeline.ATS_SCRAPERS.get(ats)
        if fetch is None:
            rows.append((name, ats, 'skipped', 'not a scrapable ats'))
            continue
        try:
            postings = fetch(company)
        except Exception as exc:
            rows.append((name, ats, 'error', f'{type(exc).__name__}: {exc}'))
            continue
        note = '' if postings else 'returned 0 — verify the slug is right'
        rows.append((name, ats, str(len(postings)), note))

    print("| Company | ATS | Jobs | Note |")
    print("| --- | --- | --- | --- |")
    for name, ats, count, note in rows:
        print(f"| {name} | `{ats}` | {count} | {note} |")

    zero = [r for r in rows if r[2] in ('0', 'error')]
    if zero:
        print(
            f"\n::warning::{len(zero)} of {len(rows)} changed entries returned "
            f"no jobs or errored. That can be legitimate (no open roles right "
            f"now), but check the slug points at the right company."
        )

    return 0


if __name__ == '__main__':
    sys.exit(main())
