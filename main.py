#!/usr/bin/env python3
"""Orchestrator: runs all scrapers, applies filters, deduplicates, writes output."""
import argparse
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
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
import discover
import enhanced
from enhanced import preflight, score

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

# ATSes whose list response already carries the full job description, so it
# costs no extra request to keep it. The rest need a request per posting and
# are handled after dedup, where there are far fewer postings to pay for.
INLINE_DESCRIPTION_ATS = {'greenhouse', 'lever', 'ashby', 'gem'}

CONFIG_PATH = Path('config.yaml')
COMPANIES_PATH = Path('companies.yaml')

DEFAULT_CONFIG = {
    'recency_days': 21,
    'max_results_per_run': 200,
    'rate_limit_sleep': 0.5,
    'notify_webhook': '',
    'skip_vc_boards': False,
    'skip_simplifyjobs': False,
    # None = use scrapers.simplifyjobs.DEFAULT_LISTINGS_URL.
    'simplifyjobs_listings_url': None,
    'max_workers': 40,
    'max_concurrent_per_ats': 3,
    # Title/keyword/location filtering lives under `filters:`. See
    # filters.py for the shipped defaults and examples/infra.yaml for a
    # narrower profile. Omitted keys fall back to those defaults.
    'filters': {},
    # Enhanced mode (-e). Inert unless the flag is passed; see
    # enhanced/__init__.py for the shipped defaults.
    'enhanced': {},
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


def load_unverified(path: Path = COMPANIES_PATH) -> list[dict]:
    """Return entries flagged `# UNVERIFIED` in companies.yaml.

    The flag is a YAML *comment*, so it's invisible to yaml.safe_load and has
    to be read off the raw text. Scans line by line, tracking the current
    `- name:` block and the `ats:` within it.
    """
    unverified: list[dict] = []
    name: str | None = None
    ats = ''
    flagged = False

    def flush():
        if name and flagged:
            unverified.append({'name': name, 'ats': ats or 'unknown'})

    for raw in path.read_text().splitlines():
        stripped = raw.strip()
        if stripped.startswith('- name:'):
            flush()
            name = stripped[len('- name:'):].strip()
            ats = ''
            flagged = 'UNVERIFIED' in raw.upper()
            continue
        if name is None:
            continue
        if 'UNVERIFIED' in raw.upper():
            flagged = True
        if stripped.startswith('ats:'):
            ats = stripped[len('ats:'):].split('#')[0].strip()

    flush()
    return unverified


def is_recent(posted_date: str | None, recency_days: int) -> bool:
    """True if posted_date is within the last `recency_days` days.

    Postings with no parseable date are kept: it's better to show an
    undated posting than silently drop it.
    """
    if not posted_date:
        return True
    try:
        posted = datetime.fromisoformat(posted_date).date()
    except ValueError:
        return True
    return (date.today() - posted) <= timedelta(days=recency_days)


def wants_description(posting: dict) -> bool:
    """Whether to keep a posting's job description during the fetch.

    Gated on the hardcoded intern rule alone — not the configurable title
    exclusions — so it stays cheap and can't be tuned into discarding
    something worth scoring. Without a gate, a run would hold a description
    for every posting across ~900 companies, which is hundreds of MB for data
    the title filter discards moments later.
    """
    return filters.is_intern_role(
        posting.get('title', ''),
        posting.get('employment_type', ''),
        posting.get('commitment', ''),
    )


def _scrape_one_ats(
    company: dict,
    fetch_fn,
    semaphore: threading.Semaphore,
    rate_limit_sleep: float,
    want_description=None,
) -> tuple[str, list[dict], dict, bool]:
    # Only the scrapers that can supply a description for free accept the
    # predicate; the rest keep the original two-argument signature.
    kwargs = {}
    if want_description is not None and company['ats'] in INLINE_DESCRIPTION_ATS:
        kwargs['want_description'] = want_description

    with semaphore:
        error = False
        try:
            postings = fetch_fn(company, **kwargs)
        except Exception as exc:
            console.print(f"[yellow]warning:[/yellow] {company['name']} ({company['ats']}) failed: {exc}")
            postings = []
            error = True
        time.sleep(rate_limit_sleep)
    return company['ats'], postings, company, error


def run_ats_scrapers(
    companies: list[dict],
    rate_limit_sleep: float,
    max_workers: int = 40,
    max_concurrent_per_ats: int = 3,
    want_description=None,
) -> tuple[list[dict], dict, list[dict]]:
    """Fetch postings from every Tier 1 ATS company concurrently.

    Each ATS type is capped at max_concurrent_per_ats simultaneous requests
    to avoid hammering shared-host endpoints.
    All ATS types run in parallel with each other.

    Returns (all_postings, source_counts, problem_companies) where
    problem_companies are those that errored or returned zero jobs.
    """
    ats_types = {c['ats'] for c in companies}
    sems = {ats: threading.Semaphore(max_concurrent_per_ats) for ats in ats_types}

    all_postings: list[dict] = []
    source_counts = {name: 0 for name in ATS_SCRAPERS}
    problem_companies: list[dict] = []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(
                _scrape_one_ats, c, ATS_SCRAPERS[c['ats']], sems[c['ats']],
                rate_limit_sleep, want_description,
            ): c
            for c in companies
        }
        for future in track(as_completed(futures), total=len(companies), description="Scraping ATS companies...", console=console):
            ats_type, postings, company, error = future.result()
            all_postings.extend(postings)
            source_counts[ats_type] += len(postings)
            if error or len(postings) == 0:
                problem_companies.append({
                    'name': company['name'],
                    'ats': company['ats'],
                    'reason': 'error' if error else 'zero_jobs',
                })

    return all_postings, source_counts, problem_companies


def mark_unresponsive(names: list[str], path: Path) -> int:
    """Insert `  unresponsive: true` after each matching `- name: ...` line."""
    lines = path.read_text().splitlines(keepends=True)
    name_set = set(names)
    marked = 0
    i = 0
    while i < len(lines):
        for name in name_set:
            if lines[i].rstrip('\n').rstrip() == f'- name: {name}':
                if i + 1 >= len(lines) or 'unresponsive: true' not in lines[i + 1]:
                    lines.insert(i + 1, '  unresponsive: true\n')
                    marked += 1
                break
        i += 1
    path.write_text(''.join(lines))
    return marked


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


def run_simplifyjobs(listings_url: str | None = None) -> list[dict]:
    """Fetch Tier 3 SimplifyJobs fallback listings."""
    try:
        return simplifyjobs.fetch(listings_url)
    except Exception as exc:
        console.print(f"[yellow]warning:[/yellow] SimplifyJobs fetch failed: {exc}")
        return []


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Job scraper orchestrator")
    parser.add_argument(
        '-t',
        '--tier',
        nargs='+',
        choices=['ats', 'vc', 'simplify'],
        default=['ats', 'vc', 'simplify'],
        metavar='TIER',
        help="Which tiers to run: ats, vc, simplify (default: all). E.g. -t ats vc",
    )
    parser.add_argument(
        '-c',
        '--check-ats',
        action='store_true',
        help="Write output/ats-health.md listing companies that errored, returned 0 jobs, or are unverified; also marks them unresponsive: true in companies.yaml",
    )
    parser.add_argument(
        '-d',
        '--discovery',
        action='store_true',
        help="Append newly-discovered companies from vc/simplify posting URLs to companies.yaml.",
    )
    parser.add_argument(
        '-e',
        '--enhanced',
        action='store_true',
        help="Score postings against your resume (or your configured relevant_keywords) using a local Ollama model. Changes ordering only — nothing is filtered out by score.",
    )
    parser.add_argument(
        '--resume',
        metavar='PATH',
        help="Resume to score against: .pdf (preferred), .md or .txt. Requires --enhanced. Without it, scoring falls back to your configured relevant_keywords.",
    )
    parser.add_argument(
        '--extra',
        metavar='PATH',
        help="Additional context appended to the resume (.txt or .md). Requires --resume.",
    )

    args = parser.parse_args()

    # Silently ignoring a path the user took the trouble to type would be
    # worse than refusing it. The --extra-needs-a-resume rule is *not* checked
    # here: it applies to the merged CLI+config result, so it lives in
    # enhanced.profile.build() where the config is known.
    if not args.enhanced:
        for flag in ('resume', 'extra'):
            if getattr(args, flag):
                parser.error(f"--{flag} has no effect without --enhanced")

    return args


def main():
    args = parse_args()
    tiers = set(args.tier)

    config = load_config()

    # Enhanced mode validates everything it needs *before* the first request.
    # A run reaches scoring only after hundreds of HTTP calls, so an unpulled
    # model or an unreadable resume has to fail here, not there.
    enhanced_config = None
    if args.enhanced:
        try:
            enhanced_config = enhanced.resolve_config(config.get('enhanced'))
            profile = preflight.run(
                enhanced_config,
                config.get('filters'),
                resume_arg=args.resume,
                extra_arg=args.extra,
            )
        except enhanced.EnhancedError as exc:
            console.print(f"[bold red]enhanced mode:[/bold red] {exc}")
            raise SystemExit(1)
        for line in preflight.describe(profile, enhanced_config):
            console.print(f"[cyan]{line}[/cyan]")

    all_postings: list[dict] = []
    source_counts: dict = {}

    problem_companies: list[dict] = []

    # Tier 1 - direct ATS
    if 'ats' in tiers:
        companies = load_companies()
        console.print(f"[bold]Loaded {len(companies)} companies[/bold] (greenhouse/lever/ashby/gem/smartrecruiters/workday/eightfold/phenom)")
        ats_postings, ats_counts, ats_problems = run_ats_scrapers(
            companies,
            config['rate_limit_sleep'],
            config['max_workers'],
            config['max_concurrent_per_ats'],
            want_description=wants_description if args.enhanced else None,
        )
        all_postings.extend(ats_postings)
        source_counts.update(ats_counts)
        problem_companies.extend(ats_problems)
        console.print(f"Fetched {len(ats_postings)} ATS postings")

    # Tier 2 - VC boards
    if 'vc' in tiers and not config.get('skip_vc_boards'):
        console.print("Scraping VC boards (a16z, Sequoia, YC)...")
        vc_postings, vc_counts = run_vc_boards()
        all_postings.extend(vc_postings)
        source_counts.update(vc_counts)
        console.print(
            f"  a16z: {vc_counts['a16z']}  Sequoia: {vc_counts['sequoia']}  YC: {vc_counts['yc']}"
        )

    # Tier 3 - SimplifyJobs
    if 'simplify' in tiers and not config.get('skip_simplifyjobs'):
        console.print("Fetching SimplifyJobs listings...")
        sj_postings = run_simplifyjobs(config.get('simplifyjobs_listings_url'))
        all_postings.extend(sj_postings)
        source_counts['simplifyjobs'] = len(sj_postings)
        console.print(f"  SimplifyJobs: {len(sj_postings)} active listings")
        if not sj_postings:
            console.print(
                "  [yellow]0 listings - the repo name changes each hiring cycle; "
                "check `simplifyjobs_listings_url` in config.yaml.[/yellow]"
            )

    console.print(f"[bold]Total fetched: {len(all_postings)}[/bold]")

    # Auto-discover new companies from vc/simplify posting URLs. Opt-in via
    # --discovery because it rewrites companies.yaml, and a tracked file
    # changing as a side effect of a normal run is a surprise.
    if args.discovery:
        if not tiers & {'vc', 'simplify'}:
            console.print(
                "[yellow]--discovery needs the vc or simplify tier — those are the "
                "aggregator sources it mines apply URLs from. Nothing to discover "
                "from `--tier ats`; skipping.[/yellow]"
            )
        else:
            new_companies = discover.discover_new_companies(all_postings, COMPANIES_PATH)
            if new_companies:
                discover.append_discovered(new_companies, COMPANIES_PATH)
                console.print(
                    f"[bold cyan]Discovered {len(new_companies)} new companies[/bold cyan] — appended to companies.yaml"
                )
            else:
                console.print("--discovery: no new companies found.")

    intern_postings = filters.filter_postings(all_postings, config.get('filters'))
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

    # Enhanced scoring slots in here, after the cap: score changes ordering,
    # never inclusion, so the cap stays applied on keyword relevance and the
    # cost of scoring stays bounded by config.
    enhanced_summary = None
    if args.enhanced:
        with_description = sum(1 for p in new_postings if p.get('description_html'))
        console.print(
            f"{with_description}/{len(new_postings)} postings arrived with a "
            "job description"
        )
        new_postings = score.score_postings(
            new_postings, profile, enhanced_config, console
        )
        new_postings.sort(key=score.sort_key)
        enhanced_summary = {
            'profile': (
                f"resume ({profile.resume_path.name})" if profile.uses_resume
                else f"{len(profile.keywords)} keywords"
            ),
            'models': enhanced_config['embedding_model'],
            'bands': enhanced_config['bands'],
        }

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
    output.write_output(
        new_postings, len(all_postings), source_labels, run_date, enhanced_summary
    )
    dedup.save_seen(updated_seen)

    console.print(f"[bold]Wrote output/latest.md and output/{run_date}.md[/bold]")

    if args.check_ats:
        if 'ats' not in tiers:
            console.print(
                "[yellow]--check-ats needs the ats tier; re-run without "
                "`--tier vc`/`--tier simplify` to generate the health report.[/yellow]"
            )
            return

        errors = [p for p in problem_companies if p['reason'] == 'error']
        zeros = [p for p in problem_companies if p['reason'] == 'zero_jobs']
        unverified = load_unverified(COMPANIES_PATH)

        if not problem_companies:
            console.print(
                "[bold green]--check-ats: all ATS companies responded with at least one posting.[/bold green]"
            )
        else:
            if errors:
                console.print(f"\n[bold red]Errored ({len(errors)}):[/bold red]")
                for p in errors:
                    console.print(f"  {p['name']} ({p['ats']})")
            if zeros:
                console.print(f"\n[bold yellow]Zero jobs returned ({len(zeros)}):[/bold yellow]")
                for p in zeros:
                    console.print(f"  {p['name']} ({p['ats']})")
            names = [p['name'] for p in problem_companies]
            marked = mark_unresponsive(names, COMPANIES_PATH)
            console.print(f"\n[cyan]Marked {marked} companies as unresponsive: true in companies.yaml[/cyan]")

        report_path = output.write_ats_health(
            problem_companies, unverified, len(companies), run_date
        )
        console.print(
            f"[bold]Wrote {report_path}[/bold] "
            f"({len(errors)} errored, {len(zeros)} zero-job, {len(unverified)} unverified)"
        )


if __name__ == '__main__':
    main()
