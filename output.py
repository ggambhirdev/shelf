"""Markdown + JSON output writer."""
import json
from datetime import date
from pathlib import Path

OUTPUT_DIR = Path('output')
LATEST_PATH = OUTPUT_DIR / 'latest.md'
ALL_JSON_PATH = OUTPUT_DIR / 'all.json'

# Group postings into bands by relevance_score for the markdown report.
# We don't have per-company category metadata (companies.yaml only carries
# name/slug/ats), so score-based bands are the simplest useful grouping.
RELEVANCE_BANDS = [
    ('High Relevance', lambda s: s >= 3),
    ('Relevant', lambda s: 1 <= s <= 2),
    ('Other Intern Roles', lambda s: s == 0),
]

# Display labels for each scraper's `source` value.
SOURCE_LABELS = {
    'greenhouse': 'Greenhouse',
    'lever': 'Lever',
    'ashby': 'Ashby',
    'a16z': 'a16z',
    'sequoia': 'Sequoia',
    'yc': 'YC',
    'simplifyjobs': 'SimplifyJobs',
}


def _format_entry(posting: dict) -> str:
    source_label = SOURCE_LABELS.get(posting.get('source', ''), posting.get('source', ''))
    parts = [f"**{posting['company']}** ({source_label}) — {posting['title']}"]
    if posting.get('location'):
        parts.append(posting['location'])
    parts.append(f"[Apply]({posting['url']})")
    if posting.get('posted_date'):
        parts.append(posting['posted_date'])
    return "- " + " | ".join(parts)


def render_markdown(new_postings: list[dict], total_fetched: int, source_counts: dict, run_date: str) -> str:
    lines = [
        f"# Internship Postings — {run_date}",
        f"New since last run: {len(new_postings)} | Total fetched: {total_fetched} | "
        f"Sources: {', '.join(f'{name} ({count})' for name, count in source_counts.items())}",
        "",
        "---",
        "",
    ]

    sorted_postings = sorted(
        new_postings,
        key=lambda p: (-p.get('relevance_score', 0), p['company'].lower(), p['title'].lower()),
    )

    any_band_rendered = False
    for band_name, predicate in RELEVANCE_BANDS:
        band = [p for p in sorted_postings if predicate(p.get('relevance_score', 0))]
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


def _load_all_json() -> list[dict]:
    if ALL_JSON_PATH.exists():
        try:
            return json.loads(ALL_JSON_PATH.read_text())
        except (ValueError, OSError):
            return []
    return []


def write_output(new_postings: list[dict], total_fetched: int, source_counts: dict, run_date: str | None = None):
    """Write output/latest.md, output/YYYY-MM-DD.md, and merge into output/all.json.

    `new_postings` should already be filtered, scored, and deduplicated —
    each must carry an `id` (posting hash). all.json accumulates every
    posting ever seen (keyed by id) so it serves as the full backing store;
    the markdown reports only show what's new in this run.
    """
    run_date = run_date or date.today().isoformat()
    OUTPUT_DIR.mkdir(exist_ok=True)

    markdown = render_markdown(new_postings, total_fetched, source_counts, run_date)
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
        by_id[entry['id']] = entry

    ALL_JSON_PATH.write_text(json.dumps(list(by_id.values()), indent=2))
