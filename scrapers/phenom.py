"""Phenom People career-site scraper.

POST https://{host}/widgets
body: {"ddoKey":"refineSearch","keywords":"intern","from":0,"size":50, ...}

No auth. The careers host lives in a nested `phenom:` block per company:

    - name: Mastercard
      ats: phenom
      phenom:
        host: careers.mastercard.com

The `refineSearch` widget returns jobs with a ready-made `applyUrl`, a clean ISO
`postedDate`, and structured location. `keywords="intern"` filters server-side
(Phenom honors it), which keeps the request count sane on large enterprise
tenants; filters.py still applies downstream.
"""
import requests
from dateutil import parser as date_parser

from . import USER_AGENT

WIDGETS_URL = "https://{host}/widgets"

PAGE_SIZE = 50
MAX_PAGES = 20      # bound load: 1000 postings/company
KEYWORDS = "intern"


def _body(host_keywords: str, frm: int, size: int) -> dict:
    return {
        "lang": "en_us",
        "deviceType": "desktop",
        "country": "us",
        "pageName": "search-results",
        "ddoKey": "refineSearch",
        "sortBy": "",
        "subsearch": "",
        "from": frm,
        "jobs": True,
        "counts": True,
        "all_fields": ["category", "country", "state", "city"],
        "size": size,
        "keywords": host_keywords,
        "global": True,
    }


def fetch(company: dict, timeout: float = 15.0) -> list[dict]:
    """Fetch postings for a single Phenom-hosted company.

    Returns a list of normalized posting dicts; empty list on any error or a
    missing/malformed `phenom:` config block.
    """
    cfg = company.get("phenom") or {}
    host = cfg.get("host")
    if not host:
        return []

    url = WIDGETS_URL.format(host=host)
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    postings = []
    frm = 0
    for _ in range(MAX_PAGES):
        try:
            resp = requests.post(
                url, json=_body(KEYWORDS, frm, PAGE_SIZE), headers=headers, timeout=timeout
            )
        except requests.RequestException:
            break
        if resp.status_code != 200:
            break
        try:
            refine = resp.json().get("refineSearch") or {}
        except ValueError:
            break

        jobs = ((refine.get("data") or {}).get("jobs")) or []
        if not jobs:
            break

        for job in jobs:
            title = (job.get("title") or "").strip()
            if not title:
                continue

            location = (job.get("cityStateCountry") or job.get("location") or "").strip()

            posted_date = None
            raw = job.get("postedDate") or job.get("dateCreated")
            if raw:
                try:
                    posted_date = date_parser.parse(raw).date().isoformat()
                except (ValueError, TypeError):
                    posted_date = None

            postings.append({
                "company": company["name"],
                "title": title,
                "location": location,
                "url": (job.get("applyUrl") or "").strip(),
                "source": "phenom",
                "posted_date": posted_date,
                "employment_type": (job.get("type") or "").strip(),
                "commitment": "",
            })

        frm += PAGE_SIZE
        if frm >= refine.get("totalHits", 0):
            break

    return postings
