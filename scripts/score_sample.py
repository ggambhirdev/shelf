#!/usr/bin/env python3
"""Score real job descriptions against your keywords, and show the workings.

Answers the two questions you can't answer without running a model:

1. **Does semantic matching actually work here?** Each posting is listed with
   the keywords that matched it and how strongly, so you can see whether
   "distributed" is picking up a description that only ever says "horizontal
   scaling" — which is the whole reason for embedding rather than counting
   words.
2. **Where should the report's band thresholds go?** Cosine similarity does
   not spread evenly across 0-100, and its useful range depends on the model
   and on how specific your keywords are. This prints the distribution and
   suggests thresholds drawn from it.

Only ever uses the embedding model. The LLM stage is forced off, so running
this can never trigger a multi-GB download you didn't ask for.

    python scripts/score_sample.py
    python scripts/score_sample.py --show 2          # also print the JD text
    python scripts/score_sample.py --keywords rust,compilers,systems
"""
import argparse
import statistics
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import yaml                                                    # noqa: E402
from rich.console import Console                               # noqa: E402
from rich.table import Table                                   # noqa: E402

import enhanced                                                # noqa: E402
import filters                                                 # noqa: E402
from enhanced import ollama, preflight, score                  # noqa: E402
from enhanced import reference as reference_mod                # noqa: E402
from enhanced.text import chunk, role_description_text         # noqa: E402
from scrapers import ashby, gem, greenhouse, lever             # noqa: E402

console = Console()

# A small spread across all four ATSes that supply descriptions inline.
# Verified to return intern/new-grad postings; swap freely.
SAMPLE_COMPANIES = [
    ({'name': 'Stripe', 'slug': 'stripe', 'ats': 'greenhouse'}, greenhouse),
    ({'name': 'Ramp', 'slug': 'ramp', 'ats': 'ashby'}, ashby),
    ({'name': 'Gem', 'slug': 'gem', 'ats': 'gem'}, gem),
    ({'name': 'Belvedere Trading', 'slug': 'belvederetrading', 'ats': 'lever'}, lever),
]


def load_config() -> dict:
    path = REPO_ROOT / 'config.yaml'
    if not path.exists():
        path = REPO_ROOT / 'config.example.yaml'
    return yaml.safe_load(path.read_text()) or {}


def collect_postings(limit: int) -> list[dict]:
    """Fetch intern-titled postings that carry a description."""
    collected = []
    for company, module in SAMPLE_COMPANIES:
        try:
            postings = module.fetch(company, want_description=_is_intern)
        except Exception as exc:
            console.print(f"  [yellow]{company['name']}: {exc}[/yellow]")
            continue

        described = [p for p in postings if p.get('description_html')]
        console.print(
            f"  {company['name']} ({company['ats']}): "
            f"{len(described)} of {len(postings)} postings have a description"
        )
        collected.extend(described)

    return collected[:limit]


def _is_intern(posting: dict) -> bool:
    return filters.is_intern_role(
        posting.get('title', ''),
        posting.get('employment_type', ''),
        posting.get('commitment', ''),
    )


def score_one(text: str, keyword_vectors, keywords, cfg) -> tuple[int, list, dict]:
    """Score one description and report which keywords carried it.

    Also returns wall-clock timing. One request per posting here rather than
    one batched request for all of them, so the number reflects what a single
    posting actually costs — HTTP round-trip included.
    """
    chunks = chunk(text)
    _, doc_prefix = ollama.task_prefixes(cfg['embedding_model'])

    started = time.perf_counter()
    vectors = ollama.embed(
        cfg['ollama_url'], cfg['embedding_model'], chunks, prefix=doc_prefix
    )
    elapsed_ms = (time.perf_counter() - started) * 1000

    per_chunk = [score.keyword_similarity(v, keyword_vectors) for v in vectors]
    best, _ = score.aggregate_chunks(per_chunk)

    # Which keywords drove the best-scoring chunk.
    best_vector = vectors[per_chunk.index(max(per_chunk))] if per_chunk else []
    contributions = sorted(
        ((kw, score.cosine(best_vector, kv)) for kw, kv in zip(keywords, keyword_vectors)),
        key=lambda pair: -pair[1],
    )
    timing = {'ms': elapsed_ms, 'chunks': len(chunks), 'chars': len(text)}
    return score.to_score(best), contributions[:3], timing


def report_latency(timings: list[dict], keyword_ms: float, keyword_count: int) -> None:
    """Wall-clock cost of the embedding pass."""
    per_posting = sorted(t['ms'] for t in timings)
    total_chunks = sum(t['chunks'] for t in timings)
    total_ms = sum(per_posting)
    per_chunk = [t['ms'] / t['chunks'] for t in timings if t['chunks']]

    table = Table(show_header=True, header_style='bold', title='Embedding latency')
    table.add_column('measure')
    table.add_column('min', justify='right')
    table.add_column('median', justify='right')
    table.add_column('max', justify='right')
    table.add_row(
        'per posting (ms)',
        f'{per_posting[0]:.0f}',
        f'{statistics.median(per_posting):.0f}',
        f'{per_posting[-1]:.0f}',
    )
    if per_chunk:
        ordered = sorted(per_chunk)
        table.add_row(
            'per chunk (ms)',
            f'{ordered[0]:.0f}',
            f'{statistics.median(ordered):.0f}',
            f'{ordered[-1]:.0f}',
        )
    console.print(table)

    seconds = total_ms / 1000
    console.print(
        f"[dim]{len(timings)} postings · {total_chunks} chunks · "
        f"{seconds:.1f}s total · {total_chunks / seconds:.1f} chunks/s\n"
        f"Keyword vectors: {keyword_ms:.0f} ms for {keyword_count} keywords "
        "(once per run, then cached by the pipeline).[/dim]"
    )


def mean_vector(vectors: list[list[float]]) -> list[float]:
    """Component-wise mean of a set of vectors."""
    if not vectors:
        return []
    count = len(vectors)
    return [sum(column) / count for column in zip(*vectors)]


def centered(vectors: list[list[float]], mean: list[float]) -> list[list[float]]:
    """Subtract the corpus mean from each vector.

    Sentence embeddings occupy a narrow cone rather than the whole sphere:
    any two pieces of professional English score similarly, so raw cosine
    measures "is this the same kind of text" far more than "is this about the
    same thing". Removing the shared component is the standard fix, and it is
    what turns a 10-point spread into a usable one.
    """
    if not mean:
        return vectors
    return [[value - m for value, m in zip(vector, mean)] for vector in vectors]


def percentile(ordered: list[int], fraction: float) -> int:
    """Nearest-rank percentile of an already-sorted list."""
    if not ordered:
        return 0
    index = int(round((len(ordered) - 1) * fraction))
    return ordered[min(len(ordered) - 1, max(0, index))]


def suggest_bands(scores: list[int]) -> tuple[int, int] | None:
    """Thresholds drawn from this run's spread rather than guessed at.

    Returns None when the scores are too tightly clustered to separate — a
    suggestion that puts everything in one band is worse than no suggestion.
    """
    ordered = sorted(scores)
    strong, relevant = percentile(ordered, 0.75), percentile(ordered, 0.25)
    return (strong, relevant) if strong > relevant else None


TITLE_WEIGHT = 0.4


def compare_variants(postings, keywords, keyword_vectors, cfg) -> None:
    """Score every posting four ways and show which actually separates them.

    Raw body-only scoring is what ships today. The two candidate fixes are
    centering (widen a compressed range) and folding in the title (the
    shortest, densest, least boilerplate-laden text a posting has). This
    scores all four combinations off one set of embeddings so the choice can
    be made on evidence rather than argument.
    """
    _, doc_prefix = ollama.task_prefixes(cfg['embedding_model'])

    chunk_sets, titles = [], []
    for posting in postings:
        chunk_sets.append(chunk(role_description_text(posting)))
        titles.append(posting['title'])

    flat = [c for chunks in chunk_sets for c in chunks]
    body_vectors = ollama.embed(
        cfg['ollama_url'], cfg['embedding_model'], flat, prefix=doc_prefix
    )
    title_vectors = ollama.embed(
        cfg['ollama_url'], cfg['embedding_model'], titles, prefix=doc_prefix
    )

    corpus_mean = mean_vector(body_vectors + title_vectors)
    variants = {}

    for use_centering in (False, True):
        bodies = centered(body_vectors, corpus_mean) if use_centering else body_vectors
        heads = centered(title_vectors, corpus_mean) if use_centering else title_vectors
        keys = centered(keyword_vectors, corpus_mean) if use_centering else keyword_vectors

        body_scores, title_scores, cursor = [], [], 0
        for chunks in chunk_sets:
            vectors = bodies[cursor:cursor + len(chunks)]
            cursor += len(chunks)
            best, _ = score.aggregate_chunks(
                [score.keyword_similarity(v, keys) for v in vectors]
            )
            body_scores.append(best)
        for vector in heads:
            title_scores.append(score.keyword_similarity(vector, keys))

        label = 'centered' if use_centering else 'raw'
        variants[f'{label}, body only'] = [
            score.to_score(b) for b in body_scores
        ]
        variants[f'{label}, body + title'] = [
            score.to_score((1 - TITLE_WEIGHT) * b + TITLE_WEIGHT * t)
            for b, t in zip(body_scores, title_scores)
        ]

    table = Table(show_header=True, header_style='bold', title='Scoring variants')
    table.add_column('variant')
    table.add_column('spread', justify='right')
    table.add_column('min', justify='right')
    table.add_column('max', justify='right')
    table.add_column('ranking (best first)')
    for label, values in variants.items():
        ranked = sorted(zip(values, titles), key=lambda pair: -pair[0])
        table.add_row(
            label,
            str(max(values) - min(values)),
            str(min(values)),
            str(max(values)),
            '\n'.join(f'{v:>3}  {t[:40]}' for v, t in ranked),
        )
    console.print(table)
    console.print(
        "[dim]Wider spread means the scores can actually tell these postings "
        "apart. Check the ranking too —\na wide spread in the wrong order is "
        "worse than a narrow one in the right order.[/dim]"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=20,
                        help='max postings to score (default: 20)')
    parser.add_argument('--show', type=int, default=0, metavar='N',
                        help='also print the extracted text of the top N postings')
    parser.add_argument('--keywords',
                        help='comma-separated keywords, overriding config.yaml')
    parser.add_argument('--compare', action='store_true',
                        help='score four ways (raw/centered x body/body+title) '
                             'and show which separates the postings best')
    args = parser.parse_args()

    raw = load_config()
    cfg = enhanced.resolve_config(raw.get('enhanced'))
    # This script only needs embeddings. Forcing the LLM stage off keeps
    # preflight from requiring — and downloading — a multi-GB chat model.
    cfg['llm_stage']['top_n'] = 0

    if args.keywords:
        keyword_source = {'relevant_keywords': [k.strip() for k in args.keywords.split(',')]}
    else:
        keyword_source = raw.get('filters')

    console.print("[bold]Checking Ollama and inputs...[/bold]")
    try:
        profile = preflight.run(cfg, keyword_source)
    except enhanced.EnhancedError as exc:
        console.print(f"[bold red]{exc}[/bold red]")
        return 1

    keywords = list(profile.keywords)
    console.print(
        f"\n[bold]{len(keywords)} keywords[/bold] · {cfg['embedding_model']} · "
        f"{cfg['ollama_url']}"
    )
    console.print(f"[dim]{', '.join(keywords)}[/dim]\n")

    console.print("[bold]Fetching sample postings...[/bold]")
    postings = collect_postings(args.limit)
    if not postings:
        console.print("[yellow]No sample postings came back — try again later.[/yellow]")
        return 1

    console.print(f"\n[bold]Scoring {len(postings)} postings...[/bold]")
    query_prefix, _ = ollama.task_prefixes(cfg['embedding_model'])
    started = time.perf_counter()
    keyword_vectors = ollama.embed(
        cfg['ollama_url'], cfg['embedding_model'], keywords, prefix=query_prefix
    )
    keyword_ms = (time.perf_counter() - started) * 1000

    if args.compare:
        compare_variants(postings, keywords, keyword_vectors, cfg)
        return 0

    results, timings = [], []
    for posting in postings:
        text = role_description_text(posting)
        value, top, timing = score_one(text, keyword_vectors, keywords, cfg)
        results.append((value, posting, top, text, timing))
        timings.append(timing)
    results.sort(key=lambda r: -r[0])

    table = Table(show_header=True, header_style='bold')
    table.add_column('score', justify='right')
    table.add_column('ms', justify='right')
    table.add_column('company')
    table.add_column('title')
    table.add_column('strongest keyword matches')
    for value, posting, top, _, timing in results:
        table.add_row(
            str(value),
            f"{timing['ms']:.0f}",
            posting['company'],
            posting['title'][:44],
            '  '.join(f'{kw} {sim:.2f}' for kw, sim in top),
        )
    console.print(table)
    report_latency(timings, keyword_ms, len(keywords))

    # Seed the centering reference from this run if there isn't one yet, so
    # the first pipeline run is already centered rather than establishing it.
    if reference_mod.load(cfg['embedding_model']) is None:
        all_vectors = ollama.embed(
            cfg['ollama_url'], cfg['embedding_model'],
            [c for p in postings for c in chunk(role_description_text(p))],
            prefix=ollama.task_prefixes(cfg['embedding_model'])[1],
        )
        if reference_mod.establish(cfg['embedding_model'], all_vectors):
            console.print(
                f"\n[dim]Stored an embedding reference from {len(all_vectors)} "
                "chunks. Scores will be centered from now on.[/dim]"
            )
        else:
            console.print(
                f"\n[dim]Only {len(all_vectors)} chunks — too few to store a "
                f"centering reference (needs {reference_mod.MIN_SAMPLES}). "
                "Re-run with a higher --limit.[/dim]"
            )

    scores = [r[0] for r in results]
    console.print(
        f"\n[bold]Distribution:[/bold] min {min(scores)} · "
        f"median {int(statistics.median(scores))} · max {max(scores)}"
    )

    suggestion = suggest_bands(scores)
    if suggestion is None:
        console.print(
            "[yellow]Scores are too tightly clustered to suggest bands. That "
            "usually means the keywords are\ntoo generic to separate these "
            "postings — try more specific ones.[/yellow]"
        )
    else:
        strong, relevant = suggestion
        console.print(
            "[bold]Suggested bands for this keyword set and model:[/bold]\n"
            f"  enhanced:\n    bands:\n      strong: {strong}\n"
            f"      relevant: {relevant}"
        )
        console.print(
            "[dim]These put roughly the top quarter in 'Strong match' and the "
            "bottom quarter in 'Rest'.[/dim]"
        )

    for value, posting, _, text, _timing in results[:args.show]:
        console.print(f"\n[bold]── {value} · {posting['company']} — {posting['title']}[/bold]")
        console.print(f"[dim]{posting['url']}[/dim]")
        console.print(text[:2500] + ('…' if len(text) > 2500 else ''))

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
