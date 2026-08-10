"""Gem Job Board REST API scraper.

GET https://api.gem.com/job_board/v0/{slug}/job_posts/

The payload closely mirrors Greenhouse's (`absolute_url`, `content`,
`internal_job_id`, ...), so the full job description arrives inline under
`content` — with one difference worth knowing: Gem returns real HTML where
Greenhouse returns it escaped.
"""
from collections.abc import Callable

import requests
from dateutil import parser as date_parser

API_URL = "https://api.gem.com/job_board/v0/{slug}/job_posts/"


def fetch(
    company: dict,
    timeout: float = 15.0,
    want_description: Callable[[dict], bool] | None = None,
) -> list[dict]:
    """Fetch postings for a single company from the Gem Job Board API.

    Returns a list of normalized posting dicts. Returns an empty list on
    invalid slugs (404) or any request error.

    `want_description` decides, per posting, whether to keep the job
    description under `description_html`.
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

        posting = {
            "company": company["name"],
            "title": title,
            "location": location,
            "url": job.get("absolute_url", ""),
            "source": "gem",
            "posted_date": posted_date,
            "employment_type": employment_type,
            "commitment": "",
        }

        if want_description is not None and want_description(posting):
            content = (job.get("content") or "").strip()
            if content:
                posting["description_html"] = content

        postings.append(posting)

    return postings
