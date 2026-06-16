"""Greenhouse JSON API scraper.

GET https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true
"""
import requests
from dateutil import parser as date_parser

API_URL = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"


def fetch(company: dict, timeout: float = 15.0) -> list[dict]:
    """Fetch postings for a single company from the Greenhouse API.

    Returns a list of normalized posting dicts. Returns an empty list on
    invalid slugs (404) or any request error — callers run many companies
    in a loop and a single bad slug shouldn't halt the run.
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

    postings = []
    for job in data.get("jobs", []):
        title = job.get("title", "").strip()
        if not title:
            continue

        location = (job.get("location") or {}).get("name", "").strip()

        posted_date = None
        updated_at = job.get("updated_at")
        if updated_at:
            try:
                posted_date = date_parser.parse(updated_at).date().isoformat()
            except (ValueError, TypeError):
                posted_date = None

        postings.append({
            "company": company["name"],
            "title": title,
            "location": location,
            "url": job.get("absolute_url", ""),
            "source": "greenhouse",
            "posted_date": posted_date,
            "employment_type": "",
            "commitment": "",
        })

    return postings
