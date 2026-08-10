"""Ashby JSON API scraper.

GET https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=false

Note: this endpoint is sometimes documented as a POST with a JSON body,
but the live API rejects that with 401 Unauthorized — it's actually a
plain GET with the flag passed as a query parameter.

The full job description arrives in this same response as `descriptionHtml`,
so no extra request is needed for it.
"""
from collections.abc import Callable

import requests
from dateutil import parser as date_parser

API_URL = "https://api.ashbyhq.com/posting-api/job-board/{slug}"


def fetch(
    company: dict,
    timeout: float = 15.0,
    want_description: Callable[[dict], bool] | None = None,
) -> list[dict]:
    """Fetch postings for a single company from the Ashby API.

    Returns a list of normalized posting dicts. Returns an empty list on
    invalid slugs (404) or any request error.

    `want_description` decides, per posting, whether to keep the job
    description under `description_html`.
    """
    slug = company["slug"]
    url = API_URL.format(slug=slug)

    try:
        resp = requests.get(
            url,
            params={"includeCompensation": "false"},
            timeout=timeout,
        )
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
        title = (job.get("title") or "").strip()
        if not title:
            continue

        location = (job.get("location") or "").strip()
        employment_type = (job.get("employmentType") or "").strip()

        posted_date = None
        published_at = job.get("publishedAt")
        if published_at:
            try:
                posted_date = date_parser.parse(published_at).date().isoformat()
            except (ValueError, TypeError):
                posted_date = None

        posting = {
            "company": company["name"],
            "title": title,
            "location": location,
            "url": job.get("jobUrl", ""),
            "source": "ashby",
            "posted_date": posted_date,
            "employment_type": employment_type,
            "commitment": "",
        }

        if want_description is not None and want_description(posting):
            description = (job.get("descriptionHtml") or "").strip()
            if description:
                posting["description_html"] = description

        postings.append(posting)

    return postings
