"""Hash-based deduplication of postings across runs."""
import hashlib
import json
from pathlib import Path

STATE_FILE = Path('state/seen.json')


def posting_hash(company: str, title: str, location: str) -> str:
    """Stable dedup key for a posting.

    Not security-sensitive (it's an identity key over public fields) but
    sha256 avoids tripping security scanners for no benefit.
    """
    key = f"{company}|{title}|{location}".lower().strip()
    return hashlib.sha256(key.encode()).hexdigest()


def load_seen() -> set:
    if STATE_FILE.exists():
        return set(json.loads(STATE_FILE.read_text()).get('hashes', []))
    return set()


def save_seen(hashes: set):
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps({'hashes': sorted(hashes)}, indent=2))


def dedup_postings(postings: list[dict], seen: set) -> tuple[list[dict], set]:
    """Split postings into new ones and compute the updated seen set.

    Each posting dict is annotated with an `id` (its posting hash). Returns
    (new_postings, updated_seen_hashes) — `new_postings` excludes anything
    whose hash was already in `seen`, and postings that share a hash within
    this run are only kept once.
    """
    new_postings = []
    updated_seen = set(seen)
    seen_this_run = set()

    for posting in postings:
        h = posting_hash(posting['company'], posting['title'], posting['location'])
        if h in seen_this_run:
            continue
        seen_this_run.add(h)

        posting = dict(posting)
        posting['id'] = h

        if h not in seen:
            new_postings.append(posting)

        updated_seen.add(h)

    return new_postings, updated_seen
