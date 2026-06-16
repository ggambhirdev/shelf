"""Eightfold (eightfold.ai) Career Hub scraper.

GET https://{tenant}.eightfold.ai/api/apply/v2/jobs?domain={domain}&start=0&num=10

No auth. Two identifiers live in a nested `eightfold:` block per company:

    - name: Bayer
      ats: eightfold
      eightfold:
        tenant: bayer            # the {tenant}.eightfold.ai subdomain
        domain: bayer.com        # the ?domain= query value

The response carries a ready-made `canonicalPositionUrl` and real epoch
timestamps (`t_update` / `t_create`), so dates are clean. `num` is capped at 10
per request by the API; we page on `start`.
"""
import requests
from datetime import datetime, timezone

from . import USER_AGENT

API_URL = "https://{tenant}.eightfold.ai/api/apply/v2/jobs"
FALLBACK_URL = "https://{tenant}.eightfold.ai/careers/job/{id}"

PAGE_SIZE = 10      # API hard cap
MAX_PAGES = 50      # bound load: 500 postings/company


def _epoch_to_iso(value) -> str | None:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).date().isoformat()
    except (ValueError, TypeError, OSError):
        return None


def fetch(company: dict, timeout: float = 15.0) -> list[dict]:
    """Fetch postings for a single Eightfold-hosted company.

    Returns a list of normalized posting dicts; empty list on any error or a
    missing/malformed `eightfold:` config block.
    """
    cfg = company.get("eightfold") or {}
    tenant, domain = cfg.get("tenant"), cfg.get("domain")
    if not (tenant and domain):
        return []

    url = API_URL.format(tenant=tenant)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

    postings = []
    start = 0
    for _ in range(MAX_PAGES):
        params = {
            "domain": domain,
            "start": start,
            "num": PAGE_SIZE,
            "sort_by": "relevance",
        }
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=timeout)
        except requests.RequestException:
            break
        if resp.status_code != 200:
            break
        try:
            data = resp.json()
        except ValueError:
            break

        positions = data.get("positions") or []
        if not positions:
            break

        for pos in positions:
            title = (pos.get("name") or "").strip()
            if not title:
                continue

            location = (pos.get("location") or "").strip()
            if not location:
                locs = pos.get("locations") or []
                location = ", ".join(locs) if isinstance(locs, list) else ""

            apply_url = pos.get("canonicalPositionUrl") or FALLBACK_URL.format(
                tenant=tenant, id=pos.get("id", "")
            )
            posted_date = _epoch_to_iso(pos.get("t_update")) or _epoch_to_iso(pos.get("t_create"))

            postings.append({
                "company": company["name"],
                "title": title,
                "location": location,
                "url": apply_url,
                "source": "eightfold",
                "posted_date": posted_date,
                "employment_type": (pos.get("type") or "").strip(),
                "commitment": "",
            })

        start += PAGE_SIZE
        if start >= data.get("count", 0):
            break

    return postings
