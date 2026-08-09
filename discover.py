"""Deterministic ATS discovery from simplify/VC tier posting URLs.

Parses application URLs to extract ATS type and slug/tenant, then appends
newly-discovered companies to companies.yaml marked as # DISCOVERED.
"""
import re
from pathlib import Path

import yaml

SOURCES = {'simplifyjobs', 'a16z', 'sequoia', 'yc'}

ATS_PATTERNS = {
    'ashby':      re.compile(r'^https://jobs\.ashbyhq\.com/([^/?#]+)'),
    'greenhouse': re.compile(r'^https://(?:boards|job-boards)\.greenhouse\.io/([^/?#]+)'),
    'lever':      re.compile(r'^https://jobs\.lever\.co/([^/?#]+)'),
    'workday':    re.compile(r'^https://([^.]+)\.(wd\d+)\.myworkdayjobs\.com/([^/?#]+)'),
    'gem':        re.compile(r'^https://jobs\.gem\.com/([^/?#]+)'),
}

SECTION_HEADER = '# ── Auto-Discovered'


def parse_ats_from_url(url: str) -> tuple[str, dict] | None:
    """Return (ats_type, info_dict) for a recognized ATS URL, else None."""
    for ats, pattern in ATS_PATTERNS.items():
        m = pattern.match(url)
        if m:
            if ats == 'workday':
                return ats, {'tenant': m.group(1), 'dc': m.group(2), 'site': m.group(3)}
            return ats, {'slug': m.group(1)}
    return None


def _load_existing_identifiers(companies_path: Path) -> set[str]:
    """Return slugs and workday tenants already in companies.yaml."""
    companies = yaml.safe_load(companies_path.read_text()) or []
    identifiers = set()
    for c in companies:
        if c.get('ats') == 'workday':
            tenant = (c.get('workday') or {}).get('tenant')
            if tenant:
                identifiers.add(tenant)
        elif c.get('slug'):
            identifiers.add(c['slug'])
    return identifiers


def discover_new_companies(postings: list[dict], companies_path: Path) -> list[dict]:
    """Return new company entries inferred from simplify/VC posting URLs."""
    existing = _load_existing_identifiers(companies_path)
    seen_this_run: set[str] = set()
    new_entries: list[dict] = []

    for posting in postings:
        if posting.get('source') not in SOURCES:
            continue
        result = parse_ats_from_url(posting.get('url', ''))
        if not result:
            continue
        ats, info = result
        identifier = info.get('slug') or info.get('tenant', '')
        if not identifier or identifier in existing or identifier in seen_this_run:
            continue
        seen_this_run.add(identifier)
        entry = {'name': posting['company'], 'ats': ats}
        if ats == 'workday':
            entry['workday'] = info
        else:
            entry['slug'] = info['slug']
        new_entries.append(entry)

    return new_entries


def append_discovered(new_entries: list[dict], companies_path: Path) -> None:
    """Append new entries to companies.yaml under the Auto-Discovered section."""
    if not new_entries:
        return

    existing_text = companies_path.read_text()
    header_exists = SECTION_HEADER in existing_text

    lines: list[str] = []
    if not header_exists:
        lines.append(f'\n{SECTION_HEADER} {"─" * (79 - len(SECTION_HEADER))}\n')

    for entry in new_entries:
        lines.append(f'- name: {entry["name"]}')
        if entry['ats'] == 'workday':
            wd = entry['workday']
            lines.append(f'  ats: workday  # DISCOVERED')
            lines.append(f'  workday:')
            lines.append(f'    tenant: {wd["tenant"]}')
            lines.append(f'    dc: {wd["dc"]}')
            lines.append(f'    site: {wd["site"]}')
        else:
            lines.append(f'  slug: {entry["slug"]}')
            lines.append(f'  ats: {entry["ats"]}  # DISCOVERED')
        lines.append('')

    with companies_path.open('a') as f:
        f.write('\n'.join(lines))
