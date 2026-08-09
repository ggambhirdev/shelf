"""VC portfolio job board scrapers.

Covered:
  a16z    — jobs.a16z.com       (Consider platform, internshipOnly filter)
  Sequoia — www.sequoiacap.com  (Consider platform, internshipOnly filter)
  YC      — workatastartup.com  (WAAS search API, q=intern)

Skipped:
  Khosla Ventures — jobs.khoslaventures.com uses Getro, which requires API auth
  Founders Fund   — no jobs page; foundersfund.com/portfolio links only to companies
"""
import json
import re

import requests
from dateutil import parser as date_parser

from . import USER_AGENT

# Hard ceiling on pagination requests per board, matching the other scrapers.
# The loop below already exits on `from_idx >= total`; this bounds it even if
# the API reports a bogus total or keeps returning pages.
MAX_PAGES = 20


def _consider_fetch(page_url: str, api_base: str, board_id: str, source: str) -> list[dict]:
    """Fetch internship postings from a Consider-powered VC job board.

    Consider boards embed a session cookie and CSRF token in the initial HTML.
    Jobs are loaded via a POST to /api-boards/search-jobs with internshipOnly=true.
    The API paginates via meta.from; we loop until from >= total, capped at
    MAX_PAGES requests.
    """
    PAGE_SIZE = 100

    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT

    try:
        r = s.get(page_url, timeout=15)
    except requests.RequestException:
        return []

    m = re.search(r"window\.serverInitialData = ({.*?});\s*\n", r.text, re.DOTALL)
    if not m:
        return []
    try:
        page_data = json.loads(m.group(1))
    except ValueError:
        return []

    csrf = page_data.get("csrfToken", "")
    if not csrf:
        return []

    origin = "/".join(page_url.split("/")[:3])
    s.headers.update(
        {
            "X-CSRF-Token": csrf,
            "Accept": "application/json",
            "Origin": origin,
            "Referer": page_url,
        }
    )

    all_jobs = []
    from_idx = 0

    for _ in range(MAX_PAGES):
        body = {
            "meta": {"size": PAGE_SIZE, "from": from_idx},
            "board": {"id": board_id, "isParent": True},
            "query": {"internshipOnly": True},
            "grouped": False,
        }
        try:
            r2 = s.post(
                f"{api_base}/api-boards/search-jobs",
                json=body,
                timeout=(5, 30),
            )
        except requests.RequestException:
            break

        if r2.status_code != 200:
            break
        try:
            resp = r2.json()
        except ValueError:
            break

        jobs = resp.get("jobs", [])
        total = resp.get("total", 0)
        all_jobs.extend(jobs)
        from_idx += len(jobs)

        if not jobs or from_idx >= total:
            break

    postings = []
    for job in all_jobs:
        title = (job.get("title") or "").strip()
        if not title:
            continue

        locations = job.get("locations") or []
        location = locations[0] if locations else ""

        url = job.get("url") or job.get("applyUrl") or ""

        posted_date = None
        ts = job.get("timeStamp")
        if ts:
            try:
                posted_date = date_parser.parse(ts).date().isoformat()
            except (ValueError, TypeError):
                pass

        postings.append(
            {
                "company": (job.get("companyName") or "").strip(),
                "title": title,
                "location": location,
                "url": url,
                "source": source,
                "posted_date": posted_date,
                "employment_type": "",
                "commitment": "Internship",
            }
        )

    return postings


def fetch_a16z() -> list[dict]:
    return _consider_fetch(
        page_url="https://jobs.a16z.com/jobs?internshipOnly=true",
        api_base="https://jobs.a16z.com",
        board_id="andreessen-horowitz",
        source="a16z",
    )


def fetch_sequoia() -> list[dict]:
    # The Sequoia jobs page is on sequoiacap.com but the API lives on jobs.sequoiacap.com.
    return _consider_fetch(
        page_url="https://www.sequoiacap.com/jobs/",
        api_base="https://jobs.sequoiacap.com",
        board_id="sequoia-capital",
        source="sequoia",
    )


def fetch_yc() -> list[dict]:
    """Fetch from Y Combinator's Work at a Startup board.

    The search API is public. Apply URLs require a WAAS account
    (redirect to account.ycombinator.com/authenticate), so these listings
    are primarily useful for discovery.
    """
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT

    try:
        r = s.get(
            "https://www.workatastartup.com/jobs",
            headers={"Accept": "text/html"},
            timeout=15,
        )
    except requests.RequestException:
        return []

    csrf_m = re.search(r'name="csrf-token" content="([^"]+)"', r.text)
    if not csrf_m:
        return []

    s.headers.update(
        {
            "X-CSRF-Token": csrf_m.group(1),
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": "https://www.workatastartup.com/jobs",
        }
    )

    try:
        r2 = s.get(
            "https://www.workatastartup.com/jobs/search",
            params={"q": "intern", "type": "internship"},
            timeout=15,
        )
    except requests.RequestException:
        return []

    if r2.status_code != 200:
        return []
    try:
        data = r2.json()
    except ValueError:
        return []

    postings = []
    for job in data.get("jobs", []):
        title = (job.get("title") or "").strip()
        if not title:
            continue
        postings.append(
            {
                "company": (job.get("companyName") or "").strip(),
                "title": title,
                "location": (job.get("location") or "").strip(),
                "url": job.get("applyUrl") or "",
                "source": "yc",
                "posted_date": None,
                "employment_type": "Intern",
                "commitment": "Internship",
            }
        )

    return postings


def fetch() -> list[dict]:
    """Fetch from all supported VC boards and return a combined list."""
    postings: list[dict] = []
    for fn in (fetch_a16z, fetch_sequoia, fetch_yc):
        try:
            postings.extend(fn())
        except Exception:
            pass
    return postings
