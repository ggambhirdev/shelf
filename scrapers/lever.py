"""Lever JSON API scraper.

GET https://api.lever.co/v0/postings/{slug}?mode=json
"""
import requests
from datetime import datetime, timezone

API_URL = "https://api.lever.co/v0/postings/{slug}?mode=json"


def fetch(company: dict, timeout: float = 15.0) -> list[dict]:
    """Fetch postings for a single company from the Lever API.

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

    postings = []
    for job in data:
        title = (job.get("text") or "").strip()
        if not title:
            continue

        categories = job.get("categories") or {}
        location = (categories.get("location") or "").strip()
        commitment = (categories.get("commitment") or "").strip()

        posted_date = None
        created_at = job.get("createdAt")
        if created_at:
            try:
                posted_date = datetime.fromtimestamp(
                    int(created_at) / 1000, tz=timezone.utc
                ).date().isoformat()
            except (ValueError, TypeError, OverflowError):
                posted_date = None

        postings.append({
            "company": company["name"],
            "title": title,
            "location": location,
            "url": job.get("hostedUrl", ""),
            "source": "lever",
            "posted_date": posted_date,
            "employment_type": "",
            "commitment": commitment,
        })

    return postings
