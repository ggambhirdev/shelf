"""Score job descriptions against a profile.

The arithmetic here is deliberately simple and separated from anything that
talks to a model, so the parts that decide a posting's rank can be tested
without a server.

Two aggregations do the real work, and they operate at different levels:

1. **Across keywords, within one chunk.** A chunk's keyword score is the mean
   of its best three keyword matches. Top-1 would reward a chunk that happens
   to nail a single term; the full mean would punish every chunk for the
   fifteen keywords it has no reason to mention.
2. **Across chunks, within one posting.** The posting takes its best chunk.
   A resume matches a job description in one place — the requirements block —
   and averaging that against the company blurb and the benefits section
   dilutes precisely the signal worth having.

The second choice is the less obvious one, so both it and the alternative
(mean of the best three chunks) are recorded, and the cache keeps both. They
can be compared on real output without paying for the embeddings again.
"""
import math
import time

from . import ollama
from . import reference as reference_mod
from .text import chunk as chunk_text
from .text import role_description_text

# How many keyword similarities feed a chunk's score, and how many chunk
# scores feed the alternative aggregation kept for comparison.
TOP_K_KEYWORDS = 3
TOP_K_CHUNKS = 3


# ── pure similarity maths ────────────────────────────────────────────────

def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two vectors. 0.0 if either has no magnitude."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def top_k_mean(values, k: int) -> float:
    """Mean of the `k` largest values. 0.0 for an empty input."""
    ordered = sorted(values, reverse=True)
    if not ordered:
        return 0.0
    return sum(ordered[:k]) / min(k, len(ordered))


def keyword_similarity(chunk_vector, keyword_vectors, k: int = TOP_K_KEYWORDS) -> float:
    """How well one chunk matches a set of keywords."""
    if not keyword_vectors:
        return 0.0
    return top_k_mean(
        (cosine(chunk_vector, kv) for kv in keyword_vectors), k
    )


def aggregate_chunks(chunk_scores) -> tuple[float, float]:
    """Combine per-chunk scores into (best, mean_of_top_3).

    The first is what a posting is scored on; the second is carried purely so
    the choice between them can be settled against real output later.
    """
    scores = list(chunk_scores)
    if not scores:
        return 0.0, 0.0
    return max(scores), top_k_mean(scores, TOP_K_CHUNKS)


def blend(profile_similarity: float, keyword_similarity_: float, weights: dict) -> float:
    """Weighted combination of the two signals.

    In keyword mode the profile weight is 0, so this collapses to the keyword
    score without needing a separate code path.
    """
    return (
        weights['profile'] * profile_similarity
        + weights['keyword'] * keyword_similarity_
    )


def to_score(value: float) -> int:
    """Map a similarity in [0, 1] onto an integer 0-100.

    Clamped because cosine can go slightly negative, and a negative score
    would sort below "unscored" and read as if something had gone wrong.
    """
    return max(0, min(100, round(value * 100)))


def sort_key(posting: dict) -> tuple:
    """Ranking key: best available score, then keyword relevance, then name.

    Postings with no score sort last while staying in the report — score
    changes the order, never who is included.
    """
    llm = posting.get('llm_score')
    match = posting.get('match_score')
    best = llm if llm is not None else match
    return (
        -(best if best is not None else -1),
        -posting.get('relevance_score', 0),
        (posting.get('company') or '').lower(),
        (posting.get('title') or '').lower(),
    )


# ── orchestration ────────────────────────────────────────────────────────

def _embed_keywords(cfg: dict, keywords) -> list[list[float]]:
    """One vector per keyword.

    Embedded individually rather than as one joined string: a single vector
    over twenty terms is a centroid that means none of them, and "distributed"
    stops being able to match "horizontal scaling" on its own.
    """
    query_prefix, _ = ollama.task_prefixes(cfg['embedding_model'])
    return ollama.embed(
        cfg['ollama_url'], cfg['embedding_model'], list(keywords),
        prefix=query_prefix,
    )


def score_postings(postings: list[dict], profile, cfg: dict, console=None) -> list[dict]:
    """Annotate postings with similarity scores, in place, and return them.

    Every posting comes back regardless of what happened to it: one with no
    description, or one that failed to score, keeps its keyword
    `relevance_score` and is marked so the report can say so.
    """
    from . import cache as cache_mod

    def log(message):
        if console is not None:
            console.print(message)

    scored, reused, skipped = 0, 0, 0

    cache = cache_mod.load()
    reference = reference_mod.load(cfg['embedding_model'])
    fingerprint = cache_mod.fingerprint(profile, cfg, reference_mod.sha(reference))

    # Work out what needs embedding before embedding anything, so the whole
    # run goes out in batches rather than one request per posting.
    pending: list[tuple[dict, list[str], str]] = []
    for posting in postings:
        # Only the part of the description that is about the job. A company's
        # standard blurb is identical across all of its postings, and scoring
        # it makes the results separate employers rather than roles.
        text = role_description_text(posting)
        if not text:
            posting['enhanced_status'] = 'no_description'
            _blank(posting)
            skipped += 1
            continue

        entry = cache_mod.get(cache, posting, text, fingerprint)
        if entry is not None:
            _apply(posting, entry)
            posting['enhanced_status'] = 'scored'
            reused += 1
            continue

        pending.append((posting, chunk_text(text), text))

    if pending:
        try:
            keyword_vectors = _embed_keywords(cfg, profile.keywords)
            _, doc_prefix = ollama.task_prefixes(cfg['embedding_model'])

            flat_chunks = [c for _, chunks, _ in pending for c in chunks]
            log(
                f"Embedding {len(flat_chunks)} chunks from {len(pending)} "
                f"postings against {len(profile.keywords)} keywords..."
            )
            started = time.perf_counter()
            vectors = ollama.embed(
                cfg['ollama_url'], cfg['embedding_model'], flat_chunks,
                prefix=doc_prefix,
            )
            elapsed = time.perf_counter() - started
            # Amortized rather than measured per posting: the chunks go out in
            # batches, which is faster overall but means no single posting has
            # a wall-clock cost of its own to report.
            log(
                f"Embedded in {elapsed:.1f}s "
                f"({elapsed / len(pending) * 1000:.0f} ms/posting, "
                f"{elapsed / max(1, len(flat_chunks)) * 1000:.0f} ms/chunk, "
                f"{len(flat_chunks) / elapsed:.1f} chunks/s)"
            )

            if reference:
                # Both sides get the same treatment, or the geometry stops
                # meaning anything.
                keyword_vectors = reference_mod.center(keyword_vectors, reference)
                vectors = reference_mod.center(vectors, reference)

            cursor = 0
            for posting, chunks, text in pending:
                chunk_vectors = vectors[cursor:cursor + len(chunks)]
                cursor += len(chunks)

                per_chunk = [
                    keyword_similarity(cv, keyword_vectors) for cv in chunk_vectors
                ]
                best, top3 = aggregate_chunks(per_chunk)

                # Profile similarity arrives with resume mode; in keyword mode
                # its weight is 0, so the blend is the keyword score alone.
                combined = blend(0.0, best, profile.weights)

                entry = {
                    'keyword_score': to_score(best),
                    'profile_score': None,
                    'match_score': to_score(combined),
                    'match_score_meanof3': to_score(
                        blend(0.0, top3, profile.weights)
                    ),
                    'llm_score': None,
                    'match_reason': None,
                }
                _apply(posting, entry)
                posting['enhanced_status'] = 'scored'
                cache_mod.put(cache, posting, text, fingerprint, entry)
                scored += 1

            if reference is None:
                # Establish a reference for future runs, but don't center this
                # one with it: a mean subtracted from the very vectors that
                # produced it would make this run's scores incomparable with
                # every later run's.
                established = reference_mod.establish(cfg['embedding_model'], vectors)
                if established is not None:
                    log(
                        "[dim]Stored an embedding reference from this run. "
                        "Scores from the next run on will be centered, which "
                        "spreads them out — expect to retune "
                        "`enhanced.bands` once.[/dim]"
                    )
                else:
                    # Silence here would look like centering simply never
                    # works, rather than like it is waiting for a bigger run.
                    log(
                        f"[dim]Scores are uncentered: {len(vectors)} chunks is "
                        f"below the {reference_mod.MIN_SAMPLES} needed to store "
                        "a reliable embedding reference. A larger run will "
                        "set one.[/dim]"
                    )

        except ollama.OllamaError as exc:
            # A model failure shouldn't cost the run its scraping. Report it,
            # mark what didn't get scored, and let the report be written.
            log(f"[yellow]Scoring stopped: {exc}[/yellow]")
            for posting, _, _ in pending:
                if posting.get('enhanced_status') != 'scored':
                    posting['enhanced_status'] = 'error'
                    _blank(posting)

    cache_mod.save(cache)

    log(
        f"Scored {scored} posting(s)"
        + (f", reused {reused} from cache" if reused else '')
        + (f", {skipped} had no description" if skipped else '')
    )
    if console is not None:
        _log_distribution(postings, log)

    return postings


def _blank(posting: dict) -> None:
    """Give an unscored posting the same keys as a scored one, all empty."""
    posting.setdefault('keyword_score', None)
    posting.setdefault('profile_score', None)
    posting.setdefault('match_score', None)
    posting.setdefault('llm_score', None)
    posting.setdefault('match_reason', None)


def _apply(posting: dict, entry: dict) -> None:
    for field in (
        'keyword_score', 'profile_score', 'match_score', 'llm_score', 'match_reason'
    ):
        posting[field] = entry.get(field)


def _log_distribution(postings: list[dict], log) -> None:
    """Print where the scores landed.

    Worth showing every run: the useful range for a given model and keyword
    set isn't knowable in advance, and this is what says whether the report's
    band thresholds are set anywhere near the right place.
    """
    scores = sorted(
        p['match_score'] for p in postings if p.get('match_score') is not None
    )
    if not scores:
        return
    middle = scores[len(scores) // 2]
    log(
        f"Score range: {scores[0]}-{scores[-1]} (median {middle}) "
        f"across {len(scores)} scored posting(s)"
    )
