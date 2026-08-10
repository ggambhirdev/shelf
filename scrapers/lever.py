"""Lever JSON API scraper.

GET https://api.lever.co/v0/postings/{slug}?mode=json

The job description arrives in this same response, but split across three
fields rather than one:

    description   opening blurb (HTML)
    lists         [{text: heading, content: HTML <li> items}] — the
                  responsibilities and requirements
    additional    the remaining body (HTML), often the largest part

`descriptionPlain` exists and is tempting, but it holds only the *opening
blurb*: taking it alone would silently drop the requirements, which is the
part a resume is actually matched against. So all three are stitched back
together — see `_description_html`.
"""
import html as html_module
from collections.abc import Callable
from datetime import datetime, timezone

import requests

API_URL = "https://api.lever.co/v0/postings/{slug}?mode=json"


def _description_html(job: dict) -> str:
    """Reassemble a full description from Lever's three fields."""
    parts = [(job.get("description") or "").strip()]

    for section in job.get("lists") or []:
        heading = (section.get("text") or "").strip()
        content = (section.get("content") or "").strip()
        if not content:
            continue
        # The heading is plain text; escape it so a stray & or < can't
        # produce malformed markup for the converter downstream. quote=False
        # because this is element content, not an attribute — escaping the
        # apostrophe in "What you'll do" would only have to be undone later.
        if heading:
            parts.append(f"<h3>{html_module.escape(heading, quote=False)}</h3>")
        parts.append(f"<ul>{content}</ul>")

    parts.append((job.get("additional") or "").strip())
    return "\n".join(p for p in parts if p)


def fetch(
    company: dict,
    timeout: float = 15.0,
    want_description: Callable[[dict], bool] | None = None,
) -> list[dict]:
    """Fetch postings for a single company from the Lever API.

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

        posting = {
            "company": company["name"],
            "title": title,
            "location": location,
            "url": job.get("hostedUrl", ""),
            "source": "lever",
            "posted_date": posted_date,
            "employment_type": "",
            "commitment": commitment,
        }

        if want_description is not None and want_description(posting):
            description = _description_html(job)
            if description:
                posting["description_html"] = description

        postings.append(posting)

    return postings
