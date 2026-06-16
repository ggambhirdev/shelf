#!/usr/bin/env python3
"""Orchestrator: runs all scrapers, applies filters, deduplicates, writes output."""
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml
from rich.console import Console
from rich.progress import track

from scrapers import (
    greenhouse, lever, ashby, gem, smartrecruiters,
    workday, eightfold, phenom,
    vc_boards, simplifyjobs,
)
import filters
import dedup
import output

console = Console()

# Tier 1 direct-ATS scrapers (per-company, from companies.yaml).
ATS_SCRAPERS = {
    'greenhouse': greenhouse.fetch,
    'lever': lever.fetch,
    'ashby': ashby.fetch,
    'gem': gem.fetch,
    'smartrecruiters': smartrecruiters.fetch,
    'workday': workday.fetch,
    'eightfold': eightfold.fetch,
    'phenom': phenom.fetch,
}

CONFIG_PATH = Path('config.yaml')
COMPANIES_PATH = Path('companies.yaml')

DEFAULT_CONFIG = {
    'recency_days': 21,
    'max_results_per_run': 200,
    'rate_limit_sleep': 0.5,
    'notify_webhook': '',
    'locations_filter': [],
    'us_locations_only': True,
    'skip_vc_boards': False,
    'skip_simplifyjobs': False,
}


def load_config() -> dict:
    config = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        loaded = yaml.safe_load(CONFIG_PATH.read_text()) or {}
        config.update(loaded)
    return config


def load_companies() -> list[dict]:
    companies = yaml.safe_load(COMPANIES_PATH.read_text()) or []
    return [c for c in companies if c.get('ats') in ATS_SCRAPERS]


def is_recent(posted_date: str | None, recency_days: int) -> bool:
    """True if posted_date is within the last `recency_days` days.

    Postings with no parseable date are kept — better to show an
    undated posting than silently drop it.
    """
    if not posted_date:
        return True
    try:
        posted = datetime.fromisoformat(posted_date).date()
    except ValueError:
        return True
    return (date.today() - posted) <= timedelta(days=recency_days)


def run_ats_scrapers(companies: list[dict], rate_limit_sleep: float) -> tuple[list[dict], dict]:
    """Fetch postings from every Tier 1 ATS company.

    Returns (all_postings, source_counts). A single company's failure is
    logged and skipped, not fatal.
    """
    all_postings = []
    source_counts = {name: 0 for name in ATS_SCRAPERS}

    for company in track(companies, description="Scraping ATS companies...", console=console):
        fetch = ATS_SCRAPERS[company['ats']]
        try:
            postings = fetch(company)
        except Exception as exc:
            console.print(
                f"[yellow]warning:[/yellow] {company['name']} ({company['ats']}) failed: {exc}"
            )
            postings = []

        all_postings.extend(postings)
        source_counts[company['ats']] += len(postings)
        time.sleep(rate_limit_sleep)

    return all_postings, source_counts


def run_vc_boards() -> tuple[list[dict], dict]:
    """Fetch Tier 2 VC portfolio board postings (a16z, Sequoia, YC)."""
    source_counts = {'a16z': 0, 'sequoia': 0, 'yc': 0}
    all_postings: list[dict] = []

    for name, fetch_fn in [
        ('a16z', vc_boards.fetch_a16z),
        ('sequoia', vc_boards.fetch_sequoia),
        ('yc', vc_boards.fetch_yc),
    ]:
        try:
            postings = fetch_fn()
            all_postings.extend(postings)
            source_counts[name] = len(postings)
        except Exception as exc:
            console.print(f"[yellow]warning:[/yellow] VC board {name} failed: {exc}")

    return all_postings, source_counts


def run_simplifyjobs() -> list[dict]:
    """Fetch Tier 4 SimplifyJobs fallback listings."""
    try:
        return simplifyjobs.fetch()
    except Exception as exc:
        console.print(f"[yellow]warning:[/yellow] SimplifyJobs fetch failed: {exc}")
        return []


def main():
    config = load_config()
    companies = load_companies()
    console.print(f"[bold]Loaded {len(companies)} companies[/bold] (greenhouse/lever/ashby/gem/smartrecruiters/workday/eightfold/phenom)")

    # Tier 1
    all_postings, source_counts = run_ats_scrapers(companies, config['rate_limit_sleep'])
    console.print(f"Fetched {len(all_postings)} ATS postings")

    # Tier 2
    if not config.get('skip_vc_boards'):
        console.print("Scraping VC boards (a16z, Sequoia, YC)...")
        vc_postings, vc_counts = run_vc_boards()
        all_postings.extend(vc_postings)
        source_counts.update(vc_counts)
        console.print(
            f"  a16z: {vc_counts['a16z']}  Sequoia: {vc_counts['sequoia']}  YC: {vc_counts['yc']}"
        )

    # Tier 4
    if not config.get('skip_simplifyjobs'):
        console.print("Fetching SimplifyJobs listings...")
        sj_postings = run_simplifyjobs()
        all_postings.extend(sj_postings)
        source_counts['simplifyjobs'] = len(sj_postings)
        console.print(f"  SimplifyJobs: {len(sj_postings)} active listings")

    console.print(f"[bold]Total fetched: {len(all_postings)}[/bold]")

    intern_postings = filters.filter_postings(
        all_postings,
        config.get('locations_filter'),
        config.get('us_locations_only', True),
    )
    console.print(f"{len(intern_postings)} look like intern/co-op roles")

    recent_postings = [
        p for p in intern_postings
        if is_recent(p.get('posted_date'), config['recency_days'])
    ]
    console.print(f"{len(recent_postings)} posted within the last {config['recency_days']} days")

    seen = dedup.load_seen()
    new_postings, updated_seen = dedup.dedup_postings(recent_postings, seen)
    console.print(f"[bold green]{len(new_postings)} new postings[/bold green] since last run")

    new_postings.sort(key=lambda p: -p.get('relevance_score', 0))
    new_postings = new_postings[:config['max_results_per_run']]

    run_date = date.today().isoformat()
    source_labels = {
        'Greenhouse': source_counts.get('greenhouse', 0),
        'Lever': source_counts.get('lever', 0),
        'Ashby': source_counts.get('ashby', 0),
        'Gem': source_counts.get('gem', 0),
        'SmartRecruiters': source_counts.get('smartrecruiters', 0),
        'Workday': source_counts.get('workday', 0),
        'Eightfold': source_counts.get('eightfold', 0),
        'Phenom': source_counts.get('phenom', 0),
        'a16z': source_counts.get('a16z', 0),
        'Sequoia': source_counts.get('sequoia', 0),
        'YC': source_counts.get('yc', 0),
        'SimplifyJobs': source_counts.get('simplifyjobs', 0),
    }
    output.write_output(new_postings, len(all_postings), source_labels, run_date)
    dedup.save_seen(updated_seen)

    console.print(f"[bold]Wrote output/latest.md and output/{run_date}.md[/bold]")


if __name__ == '__main__':
    main()
