"""Enhanced mode: resume- and keyword-aware semantic scoring of job descriptions.

Opt-in via `-e` / `--enhanced`. Nothing in this package runs on a default
pipeline run, and nothing outside it changes behaviour when the flag is absent.

How it works:

1. JD text is captured inline for the ATSes that return it in the list
   response, and fetched after dedup for the ones that don't.
2. Stage 1 embeds each JD and scores it against a profile: a resume, or the
   configured `filters.relevant_keywords` when no resume is given.
3. Stage 2 runs a larger model over the top `llm_stage.top_n` postings for a
   final score and a short explanation of why each ranks highly.

This module holds config resolution and the shared exception base only, so
that importing it stays cheap and free of side effects. The submodules
(`profile`, `ollama`, `preflight`) are imported explicitly by their callers.
"""

DEFAULT_ENHANCED_CONFIG = {
    # Profile inputs. CLI --resume / --extra override these.
    'resume_path': '',
    'extra_path': '',

    'ollama_url': 'http://localhost:11434',
    'embedding_model': 'nomic-embed-text',
    'llm_model': 'qwen2.5:7b-instruct',

    # Running Ollama ourselves, in Docker, when nothing already answers at
    # ollama_url. An existing server always wins — see enhanced/container.py.
    'docker': {
        'enabled': True,
        'image': 'ollama/ollama',
        'container_name': 'shelf-ollama',
        # Named volume, so pulled models outlive the container.
        'volume': 'shelf-ollama-models',
        'startup_timeout': 120.0,
        # Extra `docker run` flags, e.g. ['--gpus', 'all'].
        'extra_args': [],
    },

    # Relative weight of the two similarity signals. With no resume these are
    # forced to 0.0 / 1.0 — see profile.build().
    'weights': {
        'profile': 0.8,
        'keyword': 0.2,
    },

    # Expansions applied to short/acronym keywords before they're embedded,
    # merged over profile.KEYWORD_EXPANSIONS.
    'keyword_expansions': {},

    # Score thresholds for the report's groupings. Cosine similarity does not
    # spread evenly across 0-100 and its useful range depends on the embedding
    # model and on how specific the keywords are, so these are meant to be
    # adjusted against the score distribution each run prints.
    'bands': {
        'strong': 80,
        'relevant': 60,
    },

    'llm_stage': {
        # Run the LLM over this many top-scoring postings. 0 disables stage 2
        # entirely and drops the LLM model requirement from preflight.
        'top_n': 25,
    },

    'jd_fetch': {
        'initial_workers_per_ats': 4,
        'min_workers_per_ats': 1,
        'max_workers_per_ats': 12,
        'success_streak': 20,
        'timeout': 20.0,
    },
}

# Keys whose values are dicts that merge key-by-key with the defaults, rather
# than replacing them wholesale. Without this, a config setting just
# `jd_fetch: {timeout: 30}` would silently drop every other jd_fetch key.
#
# `keyword_expansions` is deliberately *not* in here: it's an open-ended user
# map, merged against the built-in expansions in profile.py rather than
# against a default set of config keys.
_NESTED_KEYS = ('weights', 'bands', 'llm_stage', 'jd_fetch', 'docker')


class EnhancedError(Exception):
    """Base for every enhanced-mode failure that should exit the run.

    Callers catch this one type and print `str(exc)`; subclasses are
    responsible for producing a message that names what failed and how to fix
    it, since that message is the entire user-facing error.
    """


class EnhancedConfigError(EnhancedError):
    """The `enhanced:` block in config.yaml is malformed."""


def resolve_config(enhanced_config: dict | None = None) -> dict:
    """Merge a config `enhanced:` block over the shipped defaults.

    Every key is optional; anything omitted falls back to
    DEFAULT_ENHANCED_CONFIG. Same contract as `filters.resolve_filters()`,
    with one extra step: the nested blocks in `_NESTED_KEYS` merge per-key.

    Raises EnhancedConfigError on values that would fail confusingly later —
    a negative `top_n`, or weights that can't be normalized.
    """
    cfg = enhanced_config or {}
    if not isinstance(cfg, dict):
        raise EnhancedConfigError(
            f"`enhanced:` must be a mapping, got {type(cfg).__name__}."
        )

    unknown = set(cfg) - set(DEFAULT_ENHANCED_CONFIG)
    if unknown:
        raise EnhancedConfigError(
            f"unknown key(s) in `enhanced:`: {', '.join(sorted(unknown))}. "
            f"Valid keys: {', '.join(sorted(DEFAULT_ENHANCED_CONFIG))}."
        )

    resolved: dict = {}
    for key, default in DEFAULT_ENHANCED_CONFIG.items():
        if key in _NESTED_KEYS:
            block = cfg.get(key) or {}
            if not isinstance(block, dict):
                raise EnhancedConfigError(
                    f"`enhanced.{key}` must be a mapping, got {type(block).__name__}."
                )
            unknown_sub = set(block) - set(default)
            if unknown_sub:
                raise EnhancedConfigError(
                    f"unknown key(s) in `enhanced.{key}`: "
                    f"{', '.join(sorted(unknown_sub))}. "
                    f"Valid keys: {', '.join(sorted(default))}."
                )
            merged = dict(default)
            merged.update(block)
            resolved[key] = merged
        else:
            resolved[key] = cfg.get(key, default)

    resolved['weights'] = _normalize_weights(resolved['weights'])
    resolved['llm_stage']['top_n'] = _validate_top_n(resolved['llm_stage']['top_n'])
    return resolved


def _normalize_weights(weights: dict) -> dict:
    """Scale the two similarity weights to sum to 1.

    Normalizing rather than requiring it means `{profile: 4, keyword: 1}` is a
    legal way to say 80/20, and — more importantly — that no combination of
    weights can push a 0-100 score above 100 and break the output bands.
    """
    try:
        profile = float(weights['profile'])
        keyword = float(weights['keyword'])
    except (TypeError, ValueError) as exc:
        raise EnhancedConfigError(
            f"`enhanced.weights` values must be numbers: {exc}"
        ) from exc

    if profile < 0 or keyword < 0:
        raise EnhancedConfigError("`enhanced.weights` values must not be negative.")

    total = profile + keyword
    if total == 0:
        raise EnhancedConfigError(
            "`enhanced.weights` cannot both be 0 — there would be nothing to "
            "score against. Set at least one above 0."
        )

    return {'profile': profile / total, 'keyword': keyword / total}


def _validate_top_n(value) -> int:
    """Coerce and range-check `llm_stage.top_n`. 0 means 'skip stage 2'."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise EnhancedConfigError(
            f"`enhanced.llm_stage.top_n` must be an integer, got {value!r}."
        )
    if value < 0:
        raise EnhancedConfigError(
            f"`enhanced.llm_stage.top_n` must be 0 or greater, got {value}. "
            "Use 0 to disable the LLM stage."
        )
    return value
