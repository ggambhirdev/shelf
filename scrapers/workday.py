"""Workday CxS scraper.

POST https://{tenant}.{dc}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
body: {"appliedFacets":{},"limit":20,"offset":0,"searchText":"intern"}

No auth, but a browser User-Agent is required (bare requests get a 403). The
path components live in a nested `workday:` block per company:

    - name: NVIDIA
      ats: workday
      workday:
        tenant: nvidia
        dc: wd5                  # datacenter: wd1 / wd3 / wd5 / wd103 ...
        site: NVIDIAExternalCareerSite   # internal CxS id, NOT the URL alias

Two host layouts exist; select with the optional `host:` field (default
"myworkdayjobs"):
  - myworkdayjobs (default): tenant is a subdomain ->
        https://{tenant}.{dc}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
        apply: https://{tenant}.{dc}.myworkdayjobs.com/{site}{path}
  - myworkdaysite: tenant is in the path (e.g. Snap) ->
        https://{dc}.myworkdaysite.com/wday/cxs/{tenant}/{site}/jobs
        apply: https://{dc}.myworkdaysite.com/recruiting/{tenant}/{site}{path}

    - name: Snap
      ats: workday
      workday: {tenant: snapchat, dc: wd1, site: snap, host: myworkdaysite}

Notes / limitations:
- `limit` is capped at 20 by the API; we loop on `offset` up to MAX_PAGES.
- The list endpoint only carries a *relative* date ("Posted Today",
  "Posted 30+ Days Ago"); we approximate it. A precise `startDate` is only
  available via a per-job detail call, which is too costly to make here.
- `searchText="intern"` biases results server-side (substring match). It is not
  a hard filter on every tenant, so filters.py still does the real intern
  detection downstream.
"""
import re
import requests
from datetime import date, timedelta

from . import USER_AGENT

PAGE_SIZE = 20      # API hard cap
MAX_PAGES = 25      # bound load: 500 postings/company
SEARCH_TEXT = "intern"


def _urls(tenant: str, dc: str, site: str, host: str) -> tuple[str, str]:
    """Return (list_url, job_url_prefix) for the given host layout."""
    if host == "myworkdaysite":
        base = f"https://{dc}.myworkdaysite.com"
        job_prefix = f"{base}/recruiting/{tenant}/{site}"
    else:  # myworkdayjobs (default)
        base = f"https://{tenant}.{dc}.myworkdayjobs.com"
        job_prefix = f"{base}/{site}"
    return f"{base}/wday/cxs/{tenant}/{site}/jobs", job_prefix


def _parse_posted_on(text: str) -> str | None:
    """Approximate an ISO date from Workday's relative 'postedOn' string."""
    if not text:
        return None
    t = text.lower()
    today = date.today()
    if "today" in t:
        return today.isoformat()
    if "yesterday" in t:
        return (today - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*day", t)
    if m:
        return (today - timedelta(days=int(m.group(1)))).isoformat()
    m = re.search(r"(\d+)\+?\s*month", t)
    if m:
        return (today - timedelta(days=30 * int(m.group(1)))).isoformat()
    return None


def fetch(company: dict, timeout: float = 15.0) -> list[dict]:
    """Fetch postings for a single Workday-hosted company.

    Returns a list of normalized posting dicts; empty list on any error or a
    missing/malformed `workday:` config block.
    """
    cfg = company.get("workday") or {}
    tenant, dc, site = cfg.get("tenant"), cfg.get("dc"), cfg.get("site")
    if not (tenant and dc and site):
        return []

    list_url, job_prefix = _urls(tenant, dc, site, cfg.get("host", "myworkdayjobs"))
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    postings = []
    offset = 0
    for _ in range(MAX_PAGES):
        body = {
            "appliedFacets": {},
            "limit": PAGE_SIZE,
            "offset": offset,
            "searchText": SEARCH_TEXT,
        }
        try:
            resp = requests.post(list_url, json=body, headers=headers, timeout=timeout)
        except requests.RequestException:
            break
        if resp.status_code != 200:
            break
        try:
            data = resp.json()
        except ValueError:
            break

        jobs = data.get("jobPostings") or []
        if not jobs:
            break

        for job in jobs:
            title = (job.get("title") or "").strip()
            if not title:
                continue
            path = job.get("externalPath") or ""
            postings.append({
                "company": company["name"],
                "title": title,
                "location": (job.get("locationsText") or "").strip(),
                "url": f"{job_prefix}{path}",
                "source": "workday",
                "posted_date": _parse_posted_on(job.get("postedOn", "")),
                "employment_type": "",
                "commitment": "",
            })

        offset += PAGE_SIZE
        if offset >= data.get("total", 0):
            break

    return postings
