"""Remember scores across runs, so nothing is paid for twice.

Deduplication already stops a posting being *reported* twice, but it doesn't
help here: a run that dies partway through, or one interrupted after the
descriptions were fetched but before scoring finished, would otherwise have
to redo all of it. Worse, a posting that was marked seen but never
successfully scored would never come back.

An entry is only reused when everything that produced it is unchanged: the
description itself, the profile and keywords it was scored against, the
weights, and the models. Any of those moving invalidates it, because a score
carried over from different inputs is a wrong answer that looks like a right
one.

Lives in `state/`, which is gitignored for the same reason `seen.json` is:
these are one person's results, not repository content.
"""
import hashlib
import json
from pathlib import Path

CACHE_PATH = Path('state/enhanced-cache.json')

# Fields carried in a cache entry. `match_score_meanof3` is recorded but not
# used for ranking — it's the alternative chunk aggregation, kept so the
# choice between them can be settled on real output later.
ENTRY_FIELDS = (
    'keyword_score', 'profile_score', 'match_score', 'match_score_meanof3',
    'llm_score', 'match_reason',
)


def _sha(text: str) -> str:
    return hashlib.sha256((text or '').encode('utf-8')).hexdigest()[:16]


def fingerprint(profile, cfg: dict, reference_sha: str = 'none') -> dict:
    """Everything a score depends on besides the description itself.

    `reference_sha` identifies the centering reference in force. Scores
    computed against different references aren't comparable, so a change to it
    has to invalidate the cache just as a changed resume would.
    """
    # Serialized as JSON rather than joined with a separator: a keyword
    # containing the separator would otherwise let two different profiles
    # produce the same fingerprint, and reuse a score that isn't theirs.
    inputs = json.dumps(
        {
            'text': profile.text,
            'keywords': list(profile.keywords),
            'weights': [
                round(profile.weights['profile'], 6),
                round(profile.weights['keyword'], 6),
            ],
        },
        sort_keys=True,
    )
    return {
        'inputs_sha': _sha(inputs),
        'models': f"{cfg['embedding_model']}|{cfg['llm_model']}",
        'reference_sha': reference_sha,
    }


def load(path: Path | None = None) -> dict:
    """Read the cache, treating any damage as an empty cache.

    A corrupt cache is a performance problem, not a correctness one — losing
    it costs a re-score, so there's nothing to gain by failing the run.

    `path` resolves at call time rather than as a default argument, which
    would bind CACHE_PATH once at import and make it impossible to point
    somewhere else.
    """
    path = path or CACHE_PATH
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save(cache: dict, path: Path | None = None) -> None:
    path = path or CACHE_PATH
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(cache, indent=2, sort_keys=True))


def get(cache: dict, posting: dict, description: str, fingerprint_: dict) -> dict | None:
    """Return a usable cached entry for `posting`, or None."""
    entry = cache.get(posting.get('id'))
    if not isinstance(entry, dict):
        return None
    if entry.get('description_sha') != _sha(description):
        return None
    if entry.get('inputs_sha') != fingerprint_['inputs_sha']:
        return None
    if entry.get('models') != fingerprint_['models']:
        return None
    if entry.get('reference_sha', 'none') != fingerprint_.get('reference_sha', 'none'):
        return None
    return {field: entry.get(field) for field in ENTRY_FIELDS}


def put(
    cache: dict, posting: dict, description: str, fingerprint_: dict, entry: dict
) -> None:
    """Record `entry` against the posting and the inputs that produced it."""
    posting_id = posting.get('id')
    if not posting_id:
        return
    stored = {field: entry.get(field) for field in ENTRY_FIELDS}
    stored['description_sha'] = _sha(description)
    stored.update(fingerprint_)
    cache[posting_id] = stored
