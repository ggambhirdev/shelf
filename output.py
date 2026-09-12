"""Markdown + JSON output writer."""
import json
from datetime import date
from pathlib import Path

OUTPUT_DIR = Path('output')
LATEST_PATH = OUTPUT_DIR / 'latest.md'
ALL_JSON_PATH = OUTPUT_DIR / 'all.json'
ATS_HEALTH_PATH = OUTPUT_DIR / 'ats-health.md'

# Group postings into bands by relevance_score for the markdown report.
# We don't have per-company category metadata (companies.yaml only carries
# name/slug/ats), so score-based bands are the simplest useful grouping.
RELEVANCE_BANDS = [
    ('High Relevance', lambda s: s >= 3),
    ('Relevant', lambda s: 1 <= s <= 2),
    ('Other Intern Roles', lambda s: s == 0),
]

# Default score thresholds for enhanced runs, overridable via
# `enhanced.bands` in config.yaml.
#
# Cosine similarity does not spread evenly across 0-100, and the useful range
# depends on both the embedding model and how specific your keywords are — so
# every run prints its own score distribution, and these are meant to be set
# against those numbers rather than guessed at.
DEFAULT_BANDS = {'strong': 80, 'relevant': 60}

# Display labels for each scraper's `source` value.
SOURCE_LABELS = {
    'greenhouse': 'Greenhouse',
    'lever': 'Lever',
    'ashby': 'Ashby',
    'a16z': 'a16z',
    'sequoia': 'Sequoia',
    'yc': 'YC',
    'simplifyjobs': 'SimplifyJobs',
    'gem': 'Gem',
    'smartrecruiters': 'SmartRecruiters',
    'workday': 'Workday',
    'eightfold': 'Eightfold',
    'phenom': 'Phenom'
}


def _format_entry(posting: dict) -> str:
    source_label = SOURCE_LABELS.get(posting.get('source', ''), posting.get('source', ''))
    parts = [f"**{posting['company']}** ({source_label}) — {posting['title']}"]
    if posting.get('location'):
        parts.append(posting['location'])
    parts.append(f"[Apply]({posting['url']})")
    if posting.get('posted_date'):
        parts.append(posting['posted_date'])

    line = "- " + " | ".join(parts)

    score = posting.get('llm_score')
    if score is None:
        score = posting.get('match_score')
    if score is not None:
        line += f" — **{score}**"
    if posting.get('match_reason'):
        line += f" · {posting['match_reason']}"
    return line


def _is_enhanced(postings: list[dict]) -> bool:
    """True if this run scored anything — an unscored run renders as before."""
    return any(p.get('match_score') is not None for p in postings)


def _score_bands(
    sorted_postings: list[dict], thresholds: dict | None = None
) -> list[tuple[str, list[dict]]]:
    """Group by similarity score, with anything unscored kept in a tail."""
    limits = {**DEFAULT_BANDS, **(thresholds or {})}
    strong, relevant = limits['strong'], limits['relevant']

    scored = [p for p in sorted_postings if p.get('match_score') is not None]
    unscored = [p for p in sorted_postings if p.get('match_score') is None]

    bands = [
        (f'Strong match ({strong}+)',
         [p for p in scored if p['match_score'] >= strong]),
        (f'Worth a look ({relevant}-{strong - 1})',
         [p for p in scored if relevant <= p['match_score'] < strong]),
        (f'Rest (below {relevant})',
         [p for p in scored if p['match_score'] < relevant]),
    ]
    if unscored:
        bands.append(('Unscored', unscored))
    return bands


def _relevance_bands(sorted_postings: list[dict]) -> list[tuple[str, list[dict]]]:
    return [
        (name, [p for p in sorted_postings if predicate(p.get('relevance_score', 0))])
        for name, predicate in RELEVANCE_BANDS
    ]


def render_markdown(
    new_postings: list[dict],
    total_fetched: int,
    source_counts: dict,
    run_date: str,
    enhanced: dict | None = None,
) -> str:
    lines = [
        f"# Internship Postings — {run_date}",
        f"New since last run: {len(new_postings)} | Total fetched: {total_fetched} | "
        f"Sources: {', '.join(f'{name} ({count})' for name, count in source_counts.items())}",
    ]

    if enhanced:
        scored = sum(1 for p in new_postings if p.get('match_score') is not None)
        detail = f"Scored {scored}/{len(new_postings)} against {enhanced['profile']}"
        if enhanced.get('models'):
            detail += f" | Models: {enhanced['models']}"
        lines.append("")
        lines.append(f"_{detail}_")

    lines += ["", "---", ""]

    if _is_enhanced(new_postings):
        # Unscored postings sort last but are still listed: score changes the
        # order of the report, never who appears in it.
        sorted_postings = sorted(new_postings, key=_enhanced_sort_key)
        bands = _score_bands(sorted_postings, (enhanced or {}).get('bands'))
    else:
        sorted_postings = sorted(
            new_postings,
            key=lambda p: (-p.get('relevance_score', 0), p['company'].lower(), p['title'].lower()),
        )
        bands = _relevance_bands(sorted_postings)

    any_band_rendered = False
    for band_name, band in bands:
        if not band:
            continue
        any_band_rendered = True
        lines.append(f"## {band_name}")
        for posting in band:
            lines.append(_format_entry(posting))
        lines.append("")

    if not any_band_rendered:
        lines.append("_No new postings since last run._")
        lines.append("")

    lines.append("---")
    lines.append("_Full structured data: output/all.json_")
    lines.append("_Add companies: edit companies.yaml and open a PR_")

    return "\n".join(lines) + "\n"


def _enhanced_sort_key(posting: dict) -> tuple:
    """Best available score, then keyword relevance, then name."""
    score = posting.get('llm_score')
    if score is None:
        score = posting.get('match_score')
    return (
        -(score if score is not None else -1),
        -posting.get('relevance_score', 0),
        posting['company'].lower(),
        posting['title'].lower(),
    )


def _load_all_json() -> list[dict]:
    if ALL_JSON_PATH.exists():
        try:
            return json.loads(ALL_JSON_PATH.read_text())
        except (ValueError, OSError):
            return []
    return []


def write_output(
    new_postings: list[dict],
    total_fetched: int,
    source_counts: dict,
    run_date: str | None = None,
    enhanced: dict | None = None,
):
    """Write output/latest.md, output/YYYY-MM-DD.md, and merge into output/all.json.

    `new_postings` should already be filtered, scored, and deduplicated:
    each must carry an `id` (posting hash). all.json accumulates every
    posting ever seen (keyed by id) so it serves as the full backing store;
    the markdown reports only show what's new in this run.
    """
    run_date = run_date or date.today().isoformat()
    OUTPUT_DIR.mkdir(exist_ok=True)

    markdown = render_markdown(
        new_postings, total_fetched, source_counts, run_date, enhanced
    )
    LATEST_PATH.write_text(markdown)

    dated_path = OUTPUT_DIR / f"{run_date}.md"
    if dated_path.exists():
        i = 1
        while (OUTPUT_DIR / f"{run_date}-{i}.md").exists():
            i += 1
        dated_path = OUTPUT_DIR / f"{run_date}-{i}.md"
    dated_path.write_text(markdown)

    all_postings = _load_all_json()
    by_id = {p['id']: p for p in all_postings}
    for posting in new_postings:
        entry = {
            'id': posting['id'],
            'company': posting['company'],
            'title': posting['title'],
            'location': posting['location'],
            'url': posting['url'],
            'source': posting['source'],
            'posted_date': posting.get('posted_date'),
            'seen_date': run_date,
            'relevance_score': posting.get('relevance_score', 0),
        }
        # Enhanced fields only appear for runs that produced them, so a
        # default run's all.json keeps exactly the shape it always had.
        for field in ('keyword_score', 'profile_score', 'match_score',
                      'llm_score', 'match_reason'):
            if posting.get(field) is not None:
                entry[field] = posting[field]
        by_id[entry['id']] = entry

    ALL_JSON_PATH.write_text(json.dumps(list(by_id.values()), indent=2))


def render_ats_health(
    problem_companies: list[dict],
    unverified: list[dict],
    total_companies: int,
    run_date: str,
) -> str:
    """Render the --check-ats report.

    `problem_companies` are entries that errored or returned zero jobs this
    run, each `{name, ats, reason}`. `unverified` are entries flagged
    `# UNVERIFIED` in companies.yaml, each `{name, ats}`.
    """
    errors = sorted((p for p in problem_companies if p['reason'] == 'error'),
                    key=lambda p: (p['ats'], p['name'].lower()))
    zeros = sorted((p for p in problem_companies if p['reason'] == 'zero_jobs'),
                   key=lambda p: (p['ats'], p['name'].lower()))
    healthy = total_companies - len(errors) - len(zeros)

    lines = [
        f"# ATS health — {run_date}",
        "",
        "Generated by `python main.py --check-ats`. Regenerate rather than "
        "editing by hand.",
        "",
        f"- **{total_companies}** companies scraped",
        f"- **{healthy}** returned at least one posting",
        f"- **{len(errors)}** errored",
        f"- **{len(zeros)}** returned zero jobs",
        f"- **{len(unverified)}** flagged `# UNVERIFIED` in companies.yaml",
        "",
        "---",
        "",
    ]

    def table(rows: list[dict], caption: str) -> list[str]:
        out = [f"## {caption} ({len(rows)})", ""]
        if not rows:
            out += ["_None._", ""]
            return out
        out += ["| Company | ATS |", "| --- | --- |"]
        out += [f"| {r['name']} | `{r['ats']}` |" for r in rows]
        out += [""]
        return out

    lines += table(errors, "Errored")
    lines += [
        "These raised an exception - usually a dead or changed slug, "
        "occasionally a transient 5xx. Re-run before assuming a slug is "
        "wrong.",
        "",
    ]
    lines += table(zeros, "Returned zero jobs")
    lines += [
        "A valid board with no matching postings looks identical to a wrong "
        "slug pointing at an empty board. Verify against the company's real "
        "careers page before removing.",
        "",
    ]
    lines += table(sorted(unverified, key=lambda r: (r['ats'], r['name'].lower())),
                   "Unverified")
    lines += [
        "The `ats`/`slug` was guessed and never confirmed. See "
        "`docs/discovery.md` for how to resolve these.",
        "",
    ]

    return "\n".join(lines) + "\n"


def write_ats_health(
    problem_companies: list[dict],
    unverified: list[dict],
    total_companies: int,
    run_date: str | None = None,
) -> Path:
    """Write output/ats-health.md and return its path."""
    run_date = run_date or date.today().isoformat()
    OUTPUT_DIR.mkdir(exist_ok=True)
    ATS_HEALTH_PATH.write_text(
        render_ats_health(problem_companies, unverified, total_companies, run_date)
    )
    return ATS_HEALTH_PATH
