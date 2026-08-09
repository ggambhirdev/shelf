"""SimplifyJobs fallback scraper.

Fetches the community-maintained internship listings JSON from the
SimplifyJobs GitHub repository. This is Tier 3 — it lags ATS boards by
hours to days, but covers companies not yet in companies.yaml and those
that use Workday or other non-API-friendly ATS systems.

The repo name changes each hiring cycle (Summer2026-Internships,
Summer2027-Internships, ...), so the URL is configurable: set
`simplifyjobs_listings_url` in config.yaml when a new cycle opens. The
default below points at the current one.
"""
from datetime import date, datetime, timezone

import requests

DEFAULT_LISTINGS_URL = (
    "https://raw.githubusercontent.com/SimplifyJobs/"
    "Summer2026-Internships/refs/heads/dev/.github/scripts/listings.json"
)

_CURRENT_YEAR = date.today().year
_KEEP_YEARS = {_CURRENT_YEAR, _CURRENT_YEAR + 1}


def _term_is_current(term: str) -> bool:
    """True if the term represents a current or future hiring cycle."""
    if not term or term == "N/A":
        return True
    return any(str(year) in term for year in _KEEP_YEARS)


def fetch(listings_url: str | None = None, timeout: float = 30.0) -> list[dict]:
    """Return active internship listings from SimplifyJobs.

    `listings_url` overrides DEFAULT_LISTINGS_URL — pass the next cycle's
    repo once it opens.

    Filters applied:
      - active == true and is_visible == true
      - terms list contains at least one current/future cycle (or is empty/N/A)
    """
    url = listings_url or DEFAULT_LISTINGS_URL
    try:
        resp = requests.get(url, timeout=timeout)
    except requests.RequestException:
        return []

    if resp.status_code != 200:
        return []

    try:
        listings = resp.json()
    except ValueError:
        return []

    postings = []
    for listing in listings:
        if not listing.get("active"):
            continue
        if not listing.get("is_visible", True):
            continue

        terms = listing.get("terms") or []
        if terms and not any(_term_is_current(t) for t in terms):
            continue

        title = (listing.get("title") or "").strip()
        if not title:
            continue

        locations = listing.get("locations") or []
        location = locations[0] if locations else ""

        posted_date = None
        epoch = listing.get("date_posted")
        if epoch:
            try:
                posted_date = (
                    datetime.fromtimestamp(epoch, tz=timezone.utc).date().isoformat()
                )
            except (ValueError, OSError):
                pass

        postings.append(
            {
                "company": (listing.get("company_name") or "").strip(),
                "title": title,
                "location": location,
                "url": listing.get("url") or "",
                "source": "simplifyjobs",
                "posted_date": posted_date,
                "employment_type": "",
                # All listings in this repo are internships, so the
                # is_intern_role filter will pass even when title is generic.
                "commitment": "Internship",
            }
        )

    return postings
