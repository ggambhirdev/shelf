# Internship Scraper — Implementation Specification

> **Status: original design doc.** This captures the architecture and intent.
> For current behavior the authoritative docs are: **[README.md](README.md)**
> (run/use), **[discovery.md](discovery.md)** (find a company's ATS and add it),
> **[ats-additions.md](ats-additions.md)** (per-ATS implementation notes), and
> **[not-found.md](not-found.md)** (what's not yet reachable). Some details below
> (e.g. the `direct.py` "implementation order") are aspirational and not built.

## Source Hierarchy

```
Tier 1 — ATS direct APIs          (real-time, hits the moment posted)
  Greenhouse, Lever, Ashby, Gem, SmartRecruiters, Workday, Eightfold, Phenom

Tier 2 — VC portfolio job boards   (curated, less trafficked than aggregators)
  a16z, YC, Sequoia, Benchmark, Founders Fund, Khosla

Tier 3 — Company direct pages      (HFT shops, big tech, national labs, companies not on standard ATS)
  Custom scrapers per company

Tier 4 — Fallback                  (lagging, community-maintained)
  SimplifyJobs GitHub
```

---

## Architecture

```
companies.yaml       ← master company list (~250 companies, community-contributed)
config.yaml          ← keywords, filters, settings
scrapers/
  greenhouse.py      ← Greenhouse JSON API
  lever.py           ← Lever JSON API
  ashby.py           ← Ashby JSON API
  gem.py             ← Gem Job Board REST API
  smartrecruiters.py ← SmartRecruiters Posting API
  workday.py         ← Workday CxS API (nested config; myworkdayjobs + myworkdaysite)
  eightfold.py       ← Eightfold Career Hub API (nested config)
  phenom.py          ← Phenom /widgets API (nested config)
  vc_boards.py       ← a16z, YC, Sequoia, etc.
  direct.py          ← custom scrapers for HFT/big tech/national labs (NOT yet built)
  simplifyjobs.py    ← fallback only

See discovery.md (how to add a company), ats-additions.md (per-ATS notes),
and not-found.md (what's not yet reachable).
filters.py           ← intern/co-op detection, keyword matching, exclusions
dedup.py             ← hash-based deduplication across runs
output.py            ← markdown + JSON writer
main.py              ← orchestrator, runs all scrapers, applies filters, deduplicates, writes output
state/
  seen.json          ← persistent store of seen posting hashes
output/
  latest.md          ← most recent run, human + Claude readable
  YYYY-MM-DD.md      ← dated archive per run
  all.json           ← full structured backing store
```

---

## ATS APIs

Eight ATS scrapers exist, each a module in `scrapers/` exposing
`fetch(company) -> list[dict]`:

| ATS | config in `companies.yaml` | auth |
|---|---|---|
| Greenhouse | `slug` | none |
| Lever | `slug` | none |
| Ashby | `slug` | none |
| Gem | `slug` | none |
| SmartRecruiters | `slug` (case-insensitive) | none |
| Workday | `workday: {tenant, dc, site[, host]}` | browser UA required |
| Eightfold | `eightfold: {tenant, domain}` | none |
| Phenom | `phenom: {host}` | none |

The exact endpoints, response fields, pagination caps, date handling, and the
per-ATS gotchas (Workday `site` ≠ URL alias, Eightfold `num` cap, Phenom
`/widgets` host verification, etc.) are documented in
**[ats-additions.md](ats-additions.md)**; **[discovery.md](discovery.md)** is the
runbook for finding a company's ATS and the config values to add. The shared
browser User-Agent lives in `scrapers/__init__.py` (override via the
`USER_AGENT` env var).

---

## Filters

```python
# filters.py

INTERN_TERMS = [
    'intern', 'internship', 'co-op', 'coop', 'co op',
    'student', 'undergraduate', 'summer associate',
    'new grad',  # include for breadth
]

EXCLUDE_TITLE_TERMS = [
    'senior', 'staff', 'principal', 'lead', 'manager',
    'director', 'vp ', 'vice president', 'head of',
    'marketing', 'sales', 'recruiter', 'hr ', 'legal',
    'finance', 'accounting', 'counsel', 'executive',
]

RELEVANT_KEYWORDS = [
    # infra / systems
    'infrastructure', 'systems', 'network', 'platform',
    'backend', 'distributed', 'kernel', 'cloud', 'reliability',
    'sre', 'performance', 'low-latency', 'storage',
    # general SWE — don't miss broad roles at target companies
    'software', 'engineering', 'developer', 'data',
    'security', 'compiler', 'runtime', 'embedded',
]

def is_intern_role(title: str, employment_type: str = '', commitment: str = '') -> bool:
    # Word-boundary regex (not substring `in`) so "intern" does not match
    # "International"/"Internal"/"Internet". See filters.INTERN_PATTERNS.
    combined = f"{title} {employment_type} {commitment}"
    return _INTERN_RE.search(combined) is not None

def is_excluded(title: str) -> bool:
    title_lower = title.lower()
    return any(t in title_lower for t in EXCLUDE_TITLE_TERMS)

def relevance_score(title: str) -> int:
    title_lower = title.lower()
    return sum(1 for k in RELEVANT_KEYWORDS if k in title_lower)
```

Use `relevance_score` to rank results, not hard-exclude — a generic SWE intern role at Jane Street is still worth seeing.

---

## Deduplication

```python
# dedup.py
import hashlib, json
from pathlib import Path

STATE_FILE = Path('state/seen.json')

def posting_hash(company: str, title: str, location: str) -> str:
    key = f"{company}|{title}|{location}".lower().strip()
    return hashlib.md5(key.encode()).hexdigest()

def load_seen() -> set:
    if STATE_FILE.exists():
        return set(json.loads(STATE_FILE.read_text()).get('hashes', []))
    return set()

def save_seen(hashes: set):
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps({'hashes': list(hashes)}, indent=2))
```

On each run:
1. Fetch all postings
2. Filter to intern/co-op roles
3. Load seen hashes
4. Emit only new postings (not in seen set)
5. Merge new hashes into seen set and save

---

## Output Format

### output/latest.md
```markdown
# Internship Postings — 2026-06-01
New since last run: 14 | Total fetched: 487 | Sources: Greenhouse (120), Lever (18), Ashby (12), VC (9), Direct (11)

---

## Infrastructure / Networking
- **Cloudflare** — Network Engineering Intern | Remote | [Apply](https://...) | 2026-05-31

## HFT / Quant
- **Optiver** — Software Engineering Intern | Chicago IL | [Apply](https://...)

## AI / ML
- **Anthropic** — Research Engineering Intern | San Francisco CA | [Apply](https://...)

---
_Full structured data: output/all.json_
_Add companies: edit companies.yaml and open a PR_
```

### output/all.json
```json
[
  {
    "id": "abc123",
    "company": "Cloudflare",
    "title": "Network Engineering Intern",
    "location": "Remote",
    "url": "https://...",
    "source": "greenhouse",
    "posted_date": "2026-05-31",
    "seen_date": "2026-06-01",
    "relevance_score": 3
  }
]
```

---

## VC Portfolio Boards

### a16z
```
https://jobs.a16z.com/jobs
```

### Y Combinator
```
https://www.ycombinator.com/jobs
```

### Sequoia
```
https://www.sequoiacap.com/jobs/
```

### Khosla Ventures
```
https://www.khoslaventures.com/portfolio
```

### Founders Fund
```
https://foundersfund.com/portfolio/
```

Note: VC boards are secondary. Most companies also have direct ATS endpoints. Primary value is surfacing smaller portfolio companies not yet in companies.yaml.

---

## Deployment

### Local
```bash
python main.py
# outputs to output/latest.md
```

### GitHub Actions (recommended)
```yaml
name: Daily Internship Scrape
on:
  schedule:
    - cron: '0 8 * * 1-5'   # weekdays 8am UTC
  workflow_dispatch:         # allow manual trigger

jobs:
  scrape:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v3
      - uses: actions/setup-python@v4
        with:
          python-version: '3.11'
      - run: pip install -r requirements.txt
      - run: python main.py
      - name: Commit results
        run: |
          git config user.email "action@github.com"
          git config user.name "GitHub Action"
          git add output/ state/
          git diff --staged --quiet || git commit -m "scrape: $(date +%Y-%m-%d)"
          git push
```

---

## Implementation Order

1. `companies.yaml` — already done, share with friends to expand
2. `scrapers/greenhouse.py` — start here, covers ~60% of companies
3. `filters.py` — intern detection and exclusions
4. `dedup.py` + `state/seen.json`
5. `output.py` — markdown and JSON
6. `main.py` — wire together, test Greenhouse end to end
7. `scrapers/lever.py`
8. `scrapers/ashby.py`
9. `scrapers/vc_boards.py`
10. `scrapers/direct.py` — one function per company, add incrementally
11. `scrapers/simplifyjobs.py` — add last, fallback only
12. GitHub Actions workflow

---

## Dependencies

```
requests
pyyaml
python-dateutil
rich                 # terminal output
beautifulsoup4       # direct page scrapers only
```

---

## Config (config.yaml)

```yaml
recency_days: 21          # only show postings from last N days
max_results_per_run: 200  # cap total output per run
rate_limit_sleep: 0.5     # seconds between ATS requests
notify_webhook: ""        # Discord webhook URL, leave empty to disable
locations_filter: []      # filter by location, empty = all locations
```

---

## Notes

- **Slugs marked `# unverified` / `# UNVERIFIED`** — confirm before first run (see discovery.md)
- **Workday** is now supported via its CxS API (`scrapers/workday.py`); the cost is
  per-company discovery of `tenant`/`dc`/`site`, not code. iCIMS and Oracle
  Recruiting Cloud remain unsupported (→ `ats: direct`).
- **Direct scrapers** for big tech and HFT are fragile to HTML changes — treat as best-effort
- **seen.json** should be committed to the repo — lets you track history across machines
- **Contributing** — friends add entries to companies.yaml via PR or shared Google Sheet
