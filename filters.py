"""Intern/co-op detection, keyword matching, and exclusions."""
import re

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

EXCLUDE_TITLE_TERMS = [
    'senior', 'staff', 'principal', 'lead', 'manager',
    'director', 'vp ', 'vice president', 'head of',
    'marketing', 'sales', 'recruiter', 'hr ', 'legal',
    'finance', 'accounting', 'counsel', 'executive',
]

RELEVANT_KEYWORDS = [
    # infra / systems
    'infrastructure', 'systems', 'network', 'platform',
    'backend', 'distributed', 'kernel', 'cloud', 'reliability',
    'sre', 'performance', 'low-latency', 'storage',
    # general SWE — don't miss broad roles at target companies
    'software', 'engineering', 'developer', 'data',
    'security', 'compiler', 'runtime', 'embedded',
]


def is_intern_role(title: str, employment_type: str = '', commitment: str = '') -> bool:
    combined = f"{title} {employment_type} {commitment}"
    return _INTERN_RE.search(combined) is not None


def is_excluded(title: str) -> bool:
    title_lower = title.lower()
    return any(t in title_lower for t in EXCLUDE_TITLE_TERMS)


def relevance_score(title: str) -> int:
    title_lower = title.lower()
    return sum(1 for k in RELEVANT_KEYWORDS if k in title_lower)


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
# Goal: drop postings that are clearly *not* US-based or remote, while
# keeping anything ambiguous (e.g. "In-Office", "Remote", "" — these give
# no signal either way, and a location-less posting is more useful shown
# than silently dropped).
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

# Canadian province abbreviations — distinct from US state abbreviations,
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
    country or city — e.g. "Sydney, Australia", "Toronto, ON",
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


def filter_postings(
    postings: list[dict],
    locations_filter: list[str] | None = None,
    us_locations_only: bool = True,
) -> list[dict]:
    """Apply intern detection, title exclusions, location filters, and scoring.

    Returns only postings that look like intern/co-op roles, are not
    excluded by title, and pass the location filters — each annotated
    with a relevance_score for ranking.

    `locations_filter` is an optional substring allowlist (from
    config.yaml). `us_locations_only`, when true, additionally drops
    postings whose location clearly indicates a non-US country or city
    (see `is_us_or_remote_or_ambiguous`); ambiguous locations are kept.
    """
    locations_filter = locations_filter or []
    results = []
    for posting in postings:
        title = posting.get('title', '')
        employment_type = posting.get('employment_type', '')
        commitment = posting.get('commitment', '')
        location = posting.get('location', '')

        if not is_intern_role(title, employment_type, commitment):
            continue
        if is_excluded(title):
            continue
        if not matches_location(location, locations_filter):
            continue
        if us_locations_only and not is_us_or_remote_or_ambiguous(location):
            continue

        posting = dict(posting)
        posting['relevance_score'] = relevance_score(title)
        results.append(posting)

    return results
