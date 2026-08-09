"""Intern/co-op detection, keyword matching, and exclusions.

Intern detection is the one hardcoded rule here: it defines what this
project is. Everything else (which titles to exclude, which keywords
count as relevant, how to filter locations) is configurable via the
`filters:` block in `config.yaml`; the defaults below are deliberately
broad. See `examples/infra.yaml` for a narrower, infra-focused profile.
"""
import re
from functools import lru_cache

# Intern/co-op/student role detection.
#
# Matched on WORD BOUNDARIES via a compiled regex (not naive substring `in`)
# so that the stem "intern" does not fire on "International", "Internal",
# "Internet", etc. — a real source of false positives from high-volume
# enterprise sources (Workday's loose searchText returns many such titles).
#
# Each alternative tolerates a trailing plural "s"; "co-op"/"coop"/"co op"
# variants and "new grad"/"new graduate" are all covered.
INTERN_PATTERNS = [
    r'interns?',
    r'internships?',
    r'co-?op',
    r'co op',
    r'students?',
    r'undergrad(?:uate)?s?',
    r'summer associates?',
    r'new grad(?:uate)?s?',
]
_INTERN_RE = re.compile(r'\b(?:' + '|'.join(INTERN_PATTERNS) + r')\b', re.IGNORECASE)

# ── Configurable defaults ────────────────────────────────────────────────
#
# These are the shipped defaults, overridable per-key from the `filters:`
# block in config.yaml. They are intentionally generic: seniority-based
# exclusions only, and a broad software-engineering keyword set. Narrow
# them in your own config rather than editing this file - see
# `examples/infra.yaml`.

# Titles to drop outright. Defaults cover seniority/leadership levels an
# intern search should never surface. Add function-based terms (marketing,
# sales, finance, ...) in your own config if you want a narrower search.
DEFAULT_EXCLUDE_TITLE_TERMS = [
    'senior', 'staff', 'principal', 'lead', 'manager',
    'director', 'vp', 'vice president', 'head of', 'executive',
]

# Keywords that raise a posting's relevance score (one point each). Used
# only for ranking and for grouping the markdown report into bands: a
# score of 0 does not drop a posting.
DEFAULT_RELEVANT_KEYWORDS = [
    'software', 'engineer', 'engineering', 'developer', 'computer science',
    'data', 'machine learning', 'ai', 'security', 'systems', 'platform',
    'backend', 'frontend', 'full stack', 'web', 'mobile', 'cloud',
    'research', 'analytics', 'qa', 'test',
]

DEFAULT_LOCATIONS_FILTER: list[str] = []
DEFAULT_US_LOCATIONS_ONLY = False


def _bounded(term: str) -> str:
    """Wrap one escaped term in boundary assertions that fit its edges.

    A plain `\\b` on both sides is wrong for terms that start or end with a
    non-word character: `\\bc\\+\\+\\b` never matches "C++ Intern", because
    `\\b` after "+" requires an adjacent word character and the next char is
    a space. Terms like "c++", "c#", and ".net" would silently never fire.

    So pick the assertion per edge: `\\b` where the term's own edge is a word
    character, and a lookaround where it isn't.
    """
    escaped = re.escape(term)
    left = r'\b' if term[0].isalnum() or term[0] == '_' else r'(?<!\w)'
    right = r'\b' if term[-1].isalnum() or term[-1] == '_' else r'(?!\w)'
    return f'{left}{escaped}{right}'


@lru_cache(maxsize=None)
def _term_regex(terms: tuple[str, ...]) -> re.Pattern | None:
    """Compile terms into one case-insensitive word-boundary regex.

    Word boundaries, not substring `in` checks. 
    Terms are escaped, so callers can pass plain strings 
    like "low-latency" or "c++" without regex knowledge.

    Cached because this is called once per posting per run.
    """
    cleaned = [t.strip() for t in terms if t and t.strip()]
    if not cleaned:
        return None
    return re.compile(
        '|'.join(_bounded(t) for t in cleaned),
        re.IGNORECASE,
    )


def is_intern_role(title: str, employment_type: str = '', commitment: str = '') -> bool:
    combined = f"{title} {employment_type} {commitment}"
    return _INTERN_RE.search(combined) is not None


def is_excluded(title: str, exclude_terms: list[str] | None = None) -> bool:
    """True if the title contains an excluded term as a whole word."""
    terms = DEFAULT_EXCLUDE_TITLE_TERMS if exclude_terms is None else exclude_terms
    pattern = _term_regex(tuple(terms))
    return pattern is not None and pattern.search(title or '') is not None


def relevance_score(title: str, relevant_keywords: list[str] | None = None) -> int:
    """Count how many relevant keywords appear as whole words in the title."""
    keywords = DEFAULT_RELEVANT_KEYWORDS if relevant_keywords is None else relevant_keywords
    pattern = _term_regex(tuple(keywords))
    if pattern is None:
        return 0
    return len({m.group(0).lower() for m in pattern.finditer(title or '')})


def matches_location(location: str, locations_filter: list[str]) -> bool:
    """True if location passes the configured location filter.

    An empty filter list matches everything. Matching is a case-insensitive
    substring check so "remote" matches "Remote - US", "NY" matches
    "New York, NY", etc.
    """
    if not locations_filter:
        return True
    location_lower = (location or '').lower()
    return any(loc.lower() in location_lower for loc in locations_filter)


# ── US / Remote location filter ──────────────────────────────────────────
#
# OFF by default (`filters.us_locations_only: false`) — this project is not
# US-only. Opt in from config.yaml if you want a US-focused search.
#
# Goal: drop postings that are clearly *not* US-based or remote, while
# keeping anything ambiguous (e.g. "In-Office", "Remote", "": these give
# no signal either way, and a location-less posting is more useful shown
# than silently dropped).
#
# Caveat: the country/city term lists below are hand-maintained and far
# from exhaustive. They are a heuristic for a US-centric search, not a
# reliable geo classifier. For non-US searches prefer `locations_filter`.
#
# Strategy: look for an explicit US signal first (state name, state
# abbreviation in a ", XX" position, "United States"/"USA"). If found, keep.
# Otherwise look for an explicit non-US signal (country name, non-US city,
# Canadian province / country-code abbreviation in a ", XX" position). If
# found, drop. If neither signal is present, keep (ambiguous).

US_STATE_NAMES = [
    'alabama', 'alaska', 'arizona', 'arkansas', 'california', 'colorado',
    'connecticut', 'delaware', 'florida', 'georgia', 'hawaii', 'idaho',
    'illinois', 'indiana', 'iowa', 'kansas', 'kentucky', 'louisiana',
    'maine', 'maryland', 'massachusetts', 'michigan', 'minnesota',
    'mississippi', 'missouri', 'montana', 'nebraska', 'nevada',
    'new hampshire', 'new jersey', 'new mexico', 'new york',
    'north carolina', 'north dakota', 'ohio', 'oklahoma', 'oregon',
    'pennsylvania', 'rhode island', 'south carolina', 'south dakota',
    'tennessee', 'texas', 'utah', 'vermont', 'virginia', 'washington',
    'west virginia', 'wisconsin', 'wyoming',
]

US_STATE_ABBREVS = {
    'AL', 'AK', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'FL', 'GA', 'HI', 'ID',
    'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD', 'MA', 'MI', 'MN', 'MS',
    'MO', 'MT', 'NE', 'NV', 'NH', 'NJ', 'NM', 'NY', 'NC', 'ND', 'OH', 'OK',
    'OR', 'PA', 'RI', 'SC', 'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV',
    'WI', 'WY', 'DC',
}

NON_US_COUNTRY_TERMS = [
    'canada', 'united kingdom', 'england', 'scotland', 'wales',
    'ireland', 'australia', 'new zealand', 'india', 'singapore',
    'germany', 'france', 'netherlands', 'spain', 'italy', 'portugal',
    'switzerland', 'sweden', 'norway', 'denmark', 'finland', 'poland',
    'japan', 'china', 'hong kong', 'taiwan', 'south korea', 'korea',
    'brazil', 'mexico', 'argentina', 'chile', 'colombia', 'israel',
    'united arab emirates', 'philippines', 'vietnam', 'indonesia',
    'malaysia', 'thailand', 'south africa', 'egypt', 'romania',
    'czech republic', 'austria', 'belgium', 'greece', 'turkey',
    'pakistan', 'bangladesh', 'nigeria', 'kenya',
]

NON_US_CITY_TERMS = [
    'toronto', 'vancouver', 'montreal', 'ottawa', 'calgary', 'waterloo',
    'london', 'manchester', 'dublin', 'cork', 'belfast',
    'sydney', 'melbourne', 'brisbane', 'auckland', 'wellington',
    'bengaluru', 'bangalore', 'hyderabad', 'mumbai', 'pune', 'delhi',
    'gurgaon', 'gurugram', 'chennai', 'noida',
    'tokyo', 'osaka', 'beijing', 'shanghai', 'shenzhen',
    'seoul', 'taipei', 'berlin', 'munich', 'amsterdam', 'paris',
    'madrid', 'barcelona', 'milan', 'zurich', 'geneva', 'stockholm',
    'oslo', 'copenhagen', 'helsinki', 'warsaw', 'prague', 'vienna',
    'brussels', 'athens', 'lisbon', 'tel aviv', 'dubai', 'manila',
    'jakarta', 'kuala lumpur', 'bangkok', 'sao paulo', 'mexico city',
]

NON_US_TERMS = NON_US_COUNTRY_TERMS + NON_US_CITY_TERMS

# Short country codes that show up as "City, CAN" / "City, AUS" / etc.
# Checked as whole words so "can" doesn't match inside other words.
NON_US_COUNTRY_CODES = {
    'can', 'aus', 'gbr', 'uk', 'ind', 'sgp', 'deu', 'fra', 'nld', 'esp',
    'ita', 'jpn', 'chn', 'kor', 'bra', 'mex', 'isr', 'are', 'phl', 'vnm',
    'idn', 'mys', 'tha', 'zaf', 'irl', 'nzl', 'col', 'chl', 'arg', 'twn',
    'hkg',
}

# Canadian province abbreviations - distinct from US state abbreviations,
# so a ", ON" or ", BC" suffix is an unambiguous non-US signal.
CANADIAN_PROVINCE_ABBREVS = {
    'AB', 'BC', 'MB', 'NB', 'NL', 'NS', 'ON', 'PE', 'QC', 'SK', 'YT', 'NT', 'NU',
}

_US_STATE_ABBREV_RE = re.compile(
    r',\s*(' + '|'.join(sorted(US_STATE_ABBREVS)) + r')\b'
)
_CA_PROVINCE_ABBREV_RE = re.compile(
    r',\s*(' + '|'.join(sorted(CANADIAN_PROVINCE_ABBREVS)) + r')\b'
)
_US_TOKEN_RE = re.compile(r'\bu\.?s\.?a?\.?\b', re.IGNORECASE)
_NON_US_CODE_RE = re.compile(
    r'\b(' + '|'.join(sorted(NON_US_COUNTRY_CODES)) + r')\b', re.IGNORECASE
)


def is_us_or_remote_or_ambiguous(location: str) -> bool:
    """True if location is US-based, remote, or gives no clear country signal.

    Only returns False when the location clearly indicates a non-US
    country or city: e.g. "Sydney, Australia", "Toronto, ON",
    "Dublin, Ireland", "Bengaluru, India". Ambiguous values like
    "In-Office", "Remote", or "" are kept.
    """
    if not location:
        return True

    loc_lower = location.lower()

    has_us_signal = (
        any(term in loc_lower for term in US_STATE_NAMES)
        or _US_STATE_ABBREV_RE.search(location) is not None
        or _US_TOKEN_RE.search(location) is not None
        or 'united states' in loc_lower
    )
    if has_us_signal:
        return True

    has_non_us_signal = (
        any(term in loc_lower for term in NON_US_TERMS)
        or _CA_PROVINCE_ABBREV_RE.search(location) is not None
        or _NON_US_CODE_RE.search(location) is not None
    )
    if has_non_us_signal:
        return False

    return True


def resolve_filters(filters_config: dict | None = None) -> dict:
    """Merge a config `filters:` block over the shipped defaults.

    Every key is optional; anything omitted falls back to the DEFAULT_*
    values above. Returns a dict with all four keys always present.
    """
    cfg = filters_config or {}
    return {
        'exclude_title_terms': cfg.get('exclude_title_terms', DEFAULT_EXCLUDE_TITLE_TERMS),
        'relevant_keywords': cfg.get('relevant_keywords', DEFAULT_RELEVANT_KEYWORDS),
        'locations_filter': cfg.get('locations_filter', DEFAULT_LOCATIONS_FILTER),
        'us_locations_only': cfg.get('us_locations_only', DEFAULT_US_LOCATIONS_ONLY),
    }


def filter_postings(postings: list[dict], filters_config: dict | None = None) -> list[dict]:
    """Apply intern detection, title exclusions, location filters, and scoring.

    Returns only postings that look like intern/co-op roles, are not
    excluded by title, and pass the location filters — each annotated
    with a relevance_score for ranking.

    `filters_config` is the `filters:` block from config.yaml; omitted
    keys fall back to the module defaults. Supported keys:

      exclude_title_terms  drop titles containing any of these whole words
      relevant_keywords    each whole-word match adds 1 to relevance_score
      locations_filter     substring allowlist; empty list = all locations
      us_locations_only    drop clearly non-US locations (ambiguous kept)
    """
    resolved = resolve_filters(filters_config)
    exclude_terms = resolved['exclude_title_terms']
    keywords = resolved['relevant_keywords']
    locations_filter = resolved['locations_filter'] or []
    us_locations_only = resolved['us_locations_only']

    results = []
    for posting in postings:
        title = posting.get('title', '')
        employment_type = posting.get('employment_type', '')
        commitment = posting.get('commitment', '')
        location = posting.get('location', '')

        if not is_intern_role(title, employment_type, commitment):
            continue
        if is_excluded(title, exclude_terms):
            continue
        if not matches_location(location, locations_filter):
            continue
        if us_locations_only and not is_us_or_remote_or_ambiguous(location):
            continue

        posting = dict(posting)
        posting['relevance_score'] = relevance_score(title, keywords)
        results.append(posting)

    return results
