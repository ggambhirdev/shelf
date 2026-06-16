# ATS additions — implementation backlog

Difficulty assessment for the ATS platforms behind the "unsupported" companies
in [`not-found.md`](./not-found.md). All endpoints below were probed live on
2026-06-15. Scored against the existing scrapers as the baseline: a clean,
no-auth JSON API (Greenhouse / Ashby / SmartRecruiters tier) ≈ **1–2**.

## The scraper contract
Each scraper is a module under `scrapers/` exposing:

```python
def fetch(company: dict, timeout: float = 15.0) -> list[dict]
```

returning normalized dicts (`company, title, location, url, source,
posted_date, employment_type, commitment`) and swallowing all errors to an
empty list. Register it in `main.py`: import it, add to `ATS_SCRAPERS`, and add
a label in `source_labels`. So "difficulty" = how hard is it to (a) discover the
per-company identifier(s), (b) get JSON out, (c) fill those fields — especially
`posted_date`.

---

## ✅ SmartRecruiters — Difficulty 2/10 — DONE
Implemented in `scrapers/smartrecruiters.py`; companies added to
`companies.yaml` under the `# ── SmartRecruiters` section.

- **Endpoint:** `GET https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset=0`
- **Auth:** none. **Dates:** `releasedDate` is a clean ISO timestamp.
- **Paging:** `limit` is capped at 100 by the API; loop on `offset` to `totalFound`.
- **Apply URL:** `https://jobs.smartrecruiters.com/{slug}/{id}`
- **Discovery:** one identifier (case-insensitive), exactly like a Greenhouse slug.
- Verified: Canva (209), Experian (661), NielsenIQ (466), Wise (343),
  Delivery Hero (1075), Visa (12), Bosch (`BoschGroup`, 4600 — skipped, mostly
  non-eng / industrial).

---

## ✅ Eightfold — Difficulty 4/10 — DONE
Implemented in `scrapers/eightfold.py`. Companies: NetApp (260), Bayer (500).
- **Endpoint:** `GET https://{tenant}.eightfold.ai/api/apply/v2/jobs?domain={domain}&start=0&num=10&sort_by=relevance`
  → `{count, positions:[{name, location, canonicalPositionUrl, t_update, t_create, type, ...}]}`.
- **Auth:** none (browser User-Agent set to be safe).
- **Dates:** ✅ `t_update` / `t_create` are epoch seconds — `datetime.fromtimestamp(..., tz=utc).date()`.
- **URL:** use `canonicalPositionUrl` directly (already absolute).
- **Paging gotcha:** `num` is **hard-capped at 10** (requesting 50 returns 10),
  so it's many small pages — Bayer's 500 took ~40s. Bounded by `MAX_PAGES=50`.
- **Discovery:** grep the careers page for `{tenant}.eightfold.ai` and the
  `domain=` value. Per-tenant quirk: some instances (Qualcomm, Micron) return
  `count: null` / 0 from this endpoint — skip or use their Workday backend instead.
- **Possible optimization:** the endpoint accepts `&query=intern` to filter
  server-side (not yet used — we pull all and let filters.py decide).

## Comeet — Difficulty 5/10 (medium, niche)
- **Endpoint:** `GET https://www.comeet.co/careers-api/2.0/company/{uid}/positions?token={token}`
  returns clean JSON **once you have the pair** — but the URL path segment
  (e.g. Cyera's `17.008`) is *not* the token. The real `uid`+`token` are
  embedded in the careers page JS and must be scraped once (regex the page).
- **Auth:** none (token acts as the key).
- **Verdict:** low ROI — Cyera was the only company in our list using it. Do
  last, if ever.

## ✅ Workday — Difficulty 6/10 — DONE
Implemented in `scrapers/workday.py`. Companies: NVIDIA, Micron, CrowdStrike,
Workday (self), Red Hat. Config block `workday: {tenant, dc, site}`.
- **Endpoint:** `POST https://{tenant}.{dc}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs`
  body `{"appliedFacets":{},"limit":20,"offset":0,"searchText":"intern"}`
  → `{total, jobPostings:[{title, externalPath, locationsText, postedOn, bulletFields}]}`.
- **Auth:** none, but **requires a browser `User-Agent`** (bare requests 403).
- **Confirmed gotchas:**
  1. **3-part discovery per company:** `tenant`, datacenter (`wd1/wd3/wd5…`), and
     the internal **`site` id**, which differs from the URL alias (NVIDIA's URL
     alias `UniversityJobs` 403s; the real CxS site is `NVIDIAExternalCareerSite`).
     Found by grepping the careers page for `wday/cxs/{tenant}/{site}`, or testing
     candidate sites against the CxS endpoint (e.g. Micron = `External`,
     CrowdStrike = `crowdstrikecareers`). **Some careers domains aren't Workday at
     all** (Dell/TI → Oracle Cloud) — detect first.
  2. **Relative dates:** list gives only `"Posted Today"` / `"Posted 30+ Days Ago"`.
     We approximate (see `_parse_posted_on`). Precise `startDate` exists only via a
     per-job detail call (`GET .../wday/cxs/{tenant}/{site}{externalPath}`) — too
     costly, skipped.
  3. **Paging cap** at 20/request (`limit:100` errors). `MAX_PAGES=25` → ≤500/co.
- **Apply URL (corrected):** `https://{tenant}.{dc}.myworkdayjobs.com/{site}{externalPath}`
  — uses the **site id**, not `/en-US/{alias}` as first guessed.
- **Note:** `searchText:"intern"` is a loose substring match (catches "Internal",
  "International"), not a hard filter — filters.py still does real intern detection.

## ✅ Phenom (Phenom People) — Difficulty 6/10 — DONE
Implemented in `scrapers/phenom.py`. Companies: Mastercard (250), HPE (38),
Adobe (32 — incl "2026 AI/ML Intern"). Config block `phenom: {host}`.
- **Endpoint:** `POST https://{host}/widgets` body
  `{"ddoKey":"refineSearch","keywords":"intern","from":0,"size":50,"jobs":true,
  "counts":true,"all_fields":["category","country","state","city"],"global":true}`
  → `{refineSearch:{totalHits, data:{jobs:[{title, applyUrl, cityStateCountry,
  postedDate, type, ...}]}}}`.
- **Auth:** none. **Dates:** ✅ `postedDate` is clean ISO. **URL:** `applyUrl`
  (already absolute; sometimes points to the Workday backend, which is fine).
- **`keywords:"intern"` does filter server-side** here (unlike Workday), keeping
  request counts low. `size:50` is honored. `MAX_PAGES=20`.
- **Gotcha:** the careers host that serves `/widgets` varies and isn't always the
  page host — Cisco (`jobs.cisco.com`) and Splunk (`www.splunk.com`) show Phenom
  markers but their `/widgets` returned 0; only hosts where the scraper returns
  jobs should be added. Detect by POSTing `/widgets` and checking `totalHits`.

## iCIMS — Difficulty 8/10 (hard; avoid as a clean ATS)
- **No public JSON.** Every `/jobs/search?...&format=json` variant probed 404'd.
  Public iCIMS portals are server-rendered HTML / iframes; the real iCIMS API is
  **authenticated** (customer ID + credentials we don't have).
- **Only options:** parse the HTML search-results pages with BeautifulSoup (fits
  the planned `direct.py` Tier-3 tier), or use the RSS feed where a tenant enables
  it. Brittle, per-tenant HTML differences, anti-bot prone.
- **Verdict:** treat as best-effort `direct`, not a first-class ATS scraper.

---

## Summary

| ATS | Difficulty | Auth | Dates | Per-company discovery | Payoff |
|---|---|---|---|---|---|
| SmartRecruiters | **2** ✅done | none | clean ISO | 1 id | low-med |
| Eightfold | **4** ✅done | none | epoch ts | tenant + domain | med |
| Comeet | 5 | token | ok | 2 tokens (scrape page) | low (niche) |
| Workday | **6** ✅done | UA only | relative ☹ | tenant + dc + site | **high** |
| Phenom | 6 ✅done | none | clean ISO | host (+ verify /widgets) | med-high |
| iCIMS | 8 | yes (real API) | n/a | HTML per tenant | med |

**Remaining:** Comeet and iCIMS only — both low priority (iCIMS via the HTML
`direct` tier). The main ongoing cost for Workday/Eightfold/Phenom is now
**per-company discovery**, not code: each new company needs its careers page
inspected for the tenant/site/domain/host (see the detect-and-extract recipe in
each section above). 10 companies wired up so far.

## Schema (implemented)
`companies.yaml`'s flat `slug` covers SmartRecruiters; the multi-field ATSes use
a nested block keyed by the ATS name. `main.py`'s `load_companies()` passes the
whole dict through, and each scraper reads `company['<ats>']`:

```yaml
- name: NVIDIA
  ats: workday
  workday:
    tenant: nvidia
    dc: wd5                          # datacenter: wd1 / wd3 / wd5 / wd103 ...
    site: NVIDIAExternalCareerSite   # internal CxS id, NOT the URL alias

- name: Bayer
  ats: eightfold
  eightfold:
    tenant: bayer
    domain: bayer.com

- name: Mastercard
  ats: phenom
  phenom:
    host: careers.mastercard.com
```

`load_companies()` in `main.py` filters on `c.get('ats') in ATS_SCRAPERS`, so a
new ATS only starts running once both its scraper is registered (done) and its
companies carry the matching `ats:` value with its nested config block.
