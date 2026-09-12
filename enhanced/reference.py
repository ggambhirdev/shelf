"""A fixed point of reference for centering embeddings.

Sentence embeddings occupy a narrow cone rather than the whole sphere: any two
pieces of professional English land within a few points of each other, so raw
cosine measures "is this the same register of text" much more than "is this
about the same thing". Subtracting a mean vector removes that shared component
and lets the remaining differences spread out.

The subtlety is *which* mean. Centering on the current run's mean gives the
widest spread, but it makes a posting's score depend on whatever else happened
to be scraped that morning — the same job scores differently tomorrow, cached
scores stop being comparable, and band thresholds drift under you. So the mean
is computed once, stored, and reused unchanged.

The run that establishes the reference is deliberately *not* centered with it.
Using a mean derived from the same vectors it is being subtracted from would
make that one run's scores incomparable with every later run's, which is the
exact problem this file exists to avoid.

Delete `state/embedding-reference.json` to start over — after a big change in
what you search for, a reference drawn from the old corpus is worth discarding.
"""
import hashlib
import json
from pathlib import Path

REFERENCE_PATH = Path('state/embedding-reference.json')

# Below this many vectors, a mean says more about the handful of postings that
# produced it than about the model. Better to wait for a bigger run.
MIN_SAMPLES = 20


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def load(model: str, path: Path | None = None) -> list[float] | None:
    """The stored reference mean for `model`, or None if there isn't one."""
    entry = _read(path or REFERENCE_PATH).get(model)
    if not isinstance(entry, dict):
        return None
    mean = entry.get('mean')
    if isinstance(mean, list) and mean:
        return mean
    return None


def establish(
    model: str, vectors: list[list[float]], path: Path | None = None
) -> list[float] | None:
    """Compute and store a reference mean for `model`.

    Returns the mean, or None when there were too few vectors to trust one.
    Never overwrites an existing reference: the whole point is that it holds
    still.
    """
    path = path or REFERENCE_PATH
    if len(vectors) < MIN_SAMPLES:
        return None

    existing = _read(path)
    if model in existing:
        return load(model, path)

    count = len(vectors)
    mean = [sum(column) / count for column in zip(*vectors)]

    existing[model] = {'mean': mean, 'samples': count, 'dims': len(mean)}
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(existing, indent=2, sort_keys=True))
    return mean


def sha(mean: list[float] | None) -> str:
    """Short digest of a reference, for cache invalidation.

    A score computed against one reference is not comparable to a score
    computed against another, so the cache has to be able to tell them apart.
    """
    if not mean:
        return 'none'
    payload = ','.join(f'{value:.6f}' for value in mean)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def center(
    vectors: list[list[float]], mean: list[float] | None
) -> list[list[float]]:
    """Subtract `mean` from each vector, leaving them alone if it doesn't fit.

    A dimension mismatch means the reference came from a different model, in
    which case centering with it would be worse than not centering at all.
    """
    if not mean:
        return vectors
    return [
        [value - m for value, m in zip(vector, mean)]
        if len(vector) == len(mean) else vector
        for vector in vectors
    ]
