"""SmartRecruiters Posting API scraper.

GET https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset=0

Public, no auth. Paginated: `limit` is capped at 100 by the API regardless of
what you request, so we loop on `offset` until we've pulled `totalFound`.
Each posting carries title, ISO `releasedDate`, a structured location, and
employment type. The public apply page is jobs.smartrecruiters.com/{slug}/{id}.
"""
import requests
from dateutil import parser as date_parser

API_URL = "https://api.smartrecruiters.com/v1/companies/{slug}/postings"
APPLY_URL = "https://jobs.smartrecruiters.com/{slug}/{id}"

PAGE_SIZE = 100
MAX_PAGES = 30  # safety cap: 3000 postings/company is plenty


def fetch(company: dict, timeout: float = 15.0) -> list[dict]:
    """Fetch postings for a single company from the SmartRecruiters API.

    Returns a list of normalized posting dicts. Returns an empty list on
    invalid slugs (404) or any request error — a single bad slug shouldn't
    halt a run over many companies.
    """
    slug = company["slug"]
    url = API_URL.format(slug=slug)

    postings = []
    offset = 0
    for _ in range(MAX_PAGES):
        try:
            resp = requests.get(
                url,
                params={"limit": PAGE_SIZE, "offset": offset},
                timeout=timeout,
            )
        except requests.RequestException:
            break

        if resp.status_code != 200:
            break

        try:
            data = resp.json()
        except ValueError:
            break

        content = data.get("content") or []
        if not content:
            break

        for job in content:
            title = (job.get("name") or "").strip()
            if not title:
                continue

            loc = job.get("location") or {}
            location = (loc.get("fullLocation") or "").strip()
            if not location:
                parts = [loc.get("city"), loc.get("region"), loc.get("country")]
                location = ", ".join(p for p in parts if p)
            if loc.get("remote"):
                location = f"{location} (Remote)".strip() if location else "Remote"

            posted_date = None
            released = job.get("releasedDate")
            if released:
                try:
                    posted_date = date_parser.parse(released).date().isoformat()
                except (ValueError, TypeError):
                    posted_date = None

            employment_type = ((job.get("typeOfEmployment") or {}).get("label") or "").strip()

            postings.append({
                "company": company["name"],
                "title": title,
                "location": location,
                "url": APPLY_URL.format(slug=slug, id=job.get("id", "")),
                "source": "smartrecruiters",
                "posted_date": posted_date,
                "employment_type": employment_type,
                "commitment": "",
            })

        offset += PAGE_SIZE
        if offset >= data.get("totalFound", 0):
            break

    return postings
