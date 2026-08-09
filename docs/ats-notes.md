# ATS & source notes

Per-platform implementation notes for everything the pipeline currently
scrapes: endpoints, auth, date handling, and the gotchas that cost time the
first go around. Read the section for a platform before adding companies to
it or changing its scraper.

For *finding* which ATS a given company uses, see
[discovery.md](discovery.md). For platforms not yet supported, see
[github-issues.md](github-issues.md).

All endpoints below were probed live on 2026-06-15.

---

## The scraper contract

Each scraper is a module under `scrapers/` exposing:

```python
def fetch(company: dict, timeout: float = 15.0) -> list[dict]
```

It takes one `companies.yaml` entry and returns normalized dicts
(`company, title, location, url, source, posted_date, employment_type, commitment`), swallowing all errors to an empty list. Register it in
`main.py`: import it, add it to `ATS_SCRAPERS`, and add a label in
`source_labels`.

## Config schema

`companies.yaml`'s flat `slug` covers the single-identifier ATSes. The
multi-field ones use a nested block keyed by the ATS name. `load_companies()`
passes the whole dict through, and each scraper reads `company['<ats>']`:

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

`load_companies()` filters on `c.get('ats') in ATS_SCRAPERS`, so a new ATS
only starts running once both its scraper is registered *and* its companies
carry the matching `ats:` value with its nested config block.

---



# Tier 1 — direct ATS APIs



## Greenhouse / Lever / Ashby / Gem

The clean cases: one case-sensitive slug, no auth, JSON out, real ISO dates.


| ATS        | Board URL                     | API                                              |
| ---------- | ----------------------------- | ------------------------------------------------ |
| Greenhouse | `boards.greenhouse.io/{slug}` | `boards-api.greenhouse.io/v1/boards/{slug}/jobs` |
| Lever      | `jobs.lever.co/{slug}`        | same host, `/v0/postings/{slug}`                 |
| Ashby      | `jobs.ashbyhq.com/{slug}`     | `api.ashbyhq.com/posting-api/job-board/{slug}`   |
| Gem        | `jobs.gem.com/{slug}`         | `api.gem.com/job_board/v0/{slug}/job_posts/`     |


**Ashby gotcha:** this endpoint is sometimes documented as a `POST` with a
JSON body. The live API rejects that with 401 — it's a plain `GET` with
`?includeCompensation=false` as a query parameter.

## SmartRecruiters

- **Endpoint:** `GET https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset=0`
- **Auth:** none. **Dates:** `releasedDate` is a clean ISO timestamp.
- **Paging:** `limit` is capped at 100 by the API; loop on `offset` to `totalFound`.
- **Apply URL:** `https://jobs.smartrecruiters.com/{slug}/{id}`
- **Discovery:** one identifier, and unlike the others it's **case-insensitive**.
- Verified: Canva (209), Experian (661), NielsenIQ (466), Wise (343),
Delivery Hero (1075), Visa (12). Bosch (`BoschGroup`, 4600) was skipped —
mostly non-eng / industrial.



## Eightfold

- **Endpoint:** `GET https://{tenant}.eightfold.ai/api/apply/v2/jobs?domain={domain}&start=0&num=10&sort_by=relevance`
→ `{count, positions:[{name, location, canonicalPositionUrl, t_update, t_create, type, ...}]}`
- **Auth:** none (browser User-Agent set to be safe).
- **Dates:** `t_update` / `t_create` are epoch seconds — `datetime.fromtimestamp(..., tz=utc).date()`.
- **URL:** use `canonicalPositionUrl` directly (already absolute).
- **Paging gotcha:** `num` is **hard-capped at 10** — requesting 50 returns 10.
So it's many small pages; Bayer's 500 took ~40s. Bounded by `MAX_PAGES=50`.
- **Discovery:** grep the careers page for `{tenant}.eightfold.ai` and the
`domain=` value.
- **Per-tenant quirk:** some instances (Qualcomm, Micron) return `count: null`
or 0 from this endpoint — skip them, or use their Workday backend instead.
- **Unused optimization:** the endpoint accepts `&query=intern` to filter
server-side. Not used — we pull all and let `filters.py` decide, so that
changing the filter config doesn't require re-tuning the scraper.



## Workday

- **Endpoint:** `POST https://{tenant}.{dc}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs`
body `{"appliedFacets":{},"limit":20,"offset":0,"searchText":"intern"}`
→ `{total, jobPostings:[{title, externalPath, locationsText, postedOn, bulletFields}]}`
- **Auth:** none, but **requires a browser** `User-Agent` — a bare requests UA
gets a 403. This is why `scrapers/__init__.py` centralizes `USER_AGENT`.
- **Apply URL:** `https://{tenant}.{dc}.myworkdayjobs.com/{site}{externalPath}`
— uses the **site id**, not `/en-US/{alias}`.

Three confirmed gotchas:

1. **3-part discovery per company:** `tenant`, datacenter (`wd1`/`wd3`/`wd5`…),
  and the internal `site` **id**, which differs from the URL alias. NVIDIA's
   URL alias `UniversityJobs` 403s; the real CxS site is
   `NVIDIAExternalCareerSite`. Find it by grepping the careers page for
   `wday/cxs/{tenant}/{site}`, or by testing candidate sites against the CxS
   endpoint (Micron = `External`, CrowdStrike = `crowdstrikecareers`). Note
   that **some careers domains aren't Workday at all** — Dell and TI are
   Oracle Cloud — so detect before assuming.
2. **Relative dates:** the list endpoint gives only `"Posted Today"` /
  `"Posted 30+ Days Ago"`, which we approximate in `_parse_posted_on`. A
   precise `startDate` exists only via a per-job detail call
   (`GET .../wday/cxs/{tenant}/{site}{externalPath}`) — one extra request per
   posting, so it's skipped.
3. **Paging cap** at 20 per request (`limit:100` errors). `MAX_PAGES=25`
  → ≤500 postings per company.

`searchText:"intern"` is a loose substring match — it catches "Internal" and
"International" — so it's a bandwidth optimization, not a filter.
`filters.py` still does the real intern detection.

## Phenom (Phenom People)

- **Endpoint:** `POST https://{host}/widgets` body
`{"ddoKey":"refineSearch","keywords":"intern","from":0,"size":50,"jobs":true, "counts":true,"all_fields":["category","country","state","city"],"global":true}`
→ `{refineSearch:{totalHits, data:{jobs:[{title, applyUrl, cityStateCountry, postedDate, type, ...}]}}}`
- **Auth:** none. **Dates:** `postedDate` is clean ISO.
- **URL:** `applyUrl` is already absolute. It sometimes points at a Workday
backend, which is fine.
- Unlike Workday, `keywords:"intern"` **does filter server-side**, keeping
request counts low. `size:50` is honored. `MAX_PAGES=20`.
- **Gotcha:** the careers host that serves `/widgets` varies and isn't always
the page host. Cisco (`jobs.cisco.com`) and Splunk (`www.splunk.com`) show
Phenom markers but their `/widgets` returns 0. Only add hosts where the
scraper actually returns jobs — verify by POSTing `/widgets` and checking
`totalHits`.

---



# Tier 2 — VC portfolio boards



## a16z and Sequoia

Both use the [Consider](https://consider.com) job board platform. The scraper
loads a session cookie and CSRF token from the public page, then calls the
`/api-boards/search-jobs` endpoint with `internshipOnly: true`. No credentials
required — the session is anonymous and expires per request.

## YC / Work at a Startup

Jobs are listed, but **apply URLs require a WAAS account** — they redirect to
`account.ycombinator.com/authenticate`. The listings are included for
discovery; you need to log into
[workatastartup.com](https://www.workatastartup.com) to actually apply.
Posting dates are not exposed by the WAAS search API.

---



# Tier 3 — SimplifyJobs

Fetches `listings.json` from the
[SimplifyJobs/Summer2026-Internships](https://github.com/SimplifyJobs/Summer2026-Internships)
GitHub repo, filtered to `active: true` entries with current/next-year terms.

**This rots annually.** When the next hiring cycle opens (a Summer2027 repo),
point `simplifyjobs_listings_url` in `config.yaml` at it;
`DEFAULT_LISTINGS_URL` in `scrapers/simplifyjobs.py` is the fallback. The
pipeline prints a warning when the tier returns zero listings, since that's
what the rot looks like from the outside.

---



# General notes

- A company returning a 404 (bad or changed slug) is skipped silently. Verify
the slug against the URL patterns above and fix it in `companies.yaml`.
- **Intern detection** (`filters.is_intern_role`) is word-boundary based, so
titles like "International" / "Internal" / "Internet" are correctly *not* treated as intern roles, while "Intern(s)", "Internship", "Co-op", "New Grad", and "Summer Associate" still match. Title exclusions and relevance keywords use the same word-boundary matching, so (for example) `lead` doesn't fire on
"Leadership" and `sales` doesn't fire on "Salesforce".
- Every scraper that paginates bounds its own work with a `MAX_PAGES` cap, so a
single high-volume enterprise tenant can't blow up a run: SmartRecruiters (30),
Workday (25), Phenom (20), Eightfold (50), VC boards (20). Greenhouse, Lever,
Ashby, Gem and SimplifyJobs return everything in one request, so they have
nothing to cap.
- Scrapers must reuse the shared `USER_AGENT` from `scrapers/__init__.py`
rather than hardcoding their own, so the (eventually stale) browser version
is updated in one place. Override per-environment with the `USER_AGENT`
environment variable.

