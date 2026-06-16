"""Gem Job Board REST API scraper.

GET https://api.gem.com/job_board/v0/{slug}/job_posts/
"""
import requests
from dateutil import parser as date_parser

API_URL = "https://api.gem.com/job_board/v0/{slug}/job_posts/"


def fetch(company: dict, timeout: float = 15.0) -> list[dict]:
    """Fetch postings for a single company from the Gem Job Board API.

    Returns a list of normalized posting dicts. Returns an empty list on
    invalid slugs (404) or any request error.
    """
    slug = company["slug"]
    url = API_URL.format(slug=slug)

    try:
        resp = requests.get(url, timeout=timeout)
    except requests.RequestException:
        return []

    if resp.status_code == 404:
        return []
    if resp.status_code != 200:
        return []

    try:
        data = resp.json()
    except ValueError:
        return []

    if not isinstance(data, list):
        return []

    postings = []
    for job in data:
        title = (job.get("title") or "").strip()
        if not title:
            continue

        location_obj = job.get("location") or {}
        location = (location_obj.get("name") or "").strip()

        posted_date = None
        for date_field in ("first_published_at", "updated_at", "created_at"):
            raw = job.get(date_field)
            if raw:
                try:
                    posted_date = date_parser.parse(raw).date().isoformat()
                    break
                except (ValueError, TypeError):
                    continue

        employment_type = (job.get("employment_type") or "").strip()

        postings.append({
            "company": company["name"],
            "title": title,
            "location": location,
            "url": job.get("absolute_url", ""),
            "source": "gem",
            "posted_date": posted_date,
            "employment_type": employment_type,
            "commitment": "",
        })

    return postings
