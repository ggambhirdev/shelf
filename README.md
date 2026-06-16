# Internship Scraper

Scrapes internship/co-op postings from multiple sources, filters them down to
relevant SWE/infra-ish intern roles, deduplicates against previous runs, and
writes a human-readable Markdown report plus a structured JSON backing store.

Sources covered:
- **Tier 1** — direct ATS APIs (per company from `companies.yaml`):
  Greenhouse, Lever, Ashby, Gem, **SmartRecruiters, Workday, Eightfold, Phenom**
- **Tier 2** — VC portfolio boards: a16z, Sequoia Capital, YC/WorkAtAStartup
- **Tier 4** — SimplifyJobs GitHub repo fallback (community-maintained)

Not yet implemented: Tier 3 direct/custom scrapers for bespoke career sites (HFT
shops, big tech, national labs), and the unsupported ATSes iCIMS / Oracle
Recruiting Cloud. See [scraper_spec.md](scraper_spec.md) for the full design
spec, [ats-additions.md](ats-additions.md) for the per-ATS implementation notes,
[discovery.md](discovery.md) for how to find a company's ATS and add it, and
[not-found.md](not-found.md) for companies the pipeline can't yet reach.

## Requirements

- Python 3.10+
- Dependencies in [requirements.txt](requirements.txt): `requests`, `pyyaml`,
  `python-dateutil`, `rich`

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Running

```bash
python main.py
```

This will:

1. Scrape companies from `companies.yaml` via the Tier 1 ATS APIs
   (Greenhouse/Lever/Ashby/Gem/SmartRecruiters/Workday/Eightfold/Phenom).
2. Scrape VC portfolio boards: a16z, Sequoia, and YC's Work at a Startup.
3. Fetch active listings from the SimplifyJobs GitHub repo.
4. Filter to intern/co-op-looking roles, score by relevance, drop excluded titles.
5. Apply the location filter and recency window from `config.yaml`.
6. Compare against `state/seen.json` and keep only postings not seen before.
7. Write the report to `output/latest.md` and `output/YYYY-MM-DD.md`, merge
   the new postings into `output/all.json`, and update `state/seen.json`.

A progress bar and summary counts are printed to the terminal as it runs.

### Output

- **`output/latest.md`** — the most recent run's report: new postings since
  last time, grouped by relevance (High Relevance / Relevant / Other Intern
  Roles), each with company, title, location, an apply link, and posting date.
- **`output/YYYY-MM-DD.md`** — a dated archive copy of the same report.
- **`output/all.json`** — the full structured backing store of every posting
  ever seen (id, company, title, location, url, source, posted_date,
  seen_date, relevance_score). Accumulates across runs, deduplicated by id.
- **`state/seen.json`** — persistent hash store used for deduplication.
  Commit this to the repo so dedup state carries across machines/CI runs.

## Configuration (`config.yaml`)

| Key | Default | Description |
| --- | --- | --- |
| `recency_days` | `21` | Only keep postings whose `posted_date` is within the last N days. Postings with no parseable date are kept. |
| `max_results_per_run` | `200` | Cap on how many new postings are written per run (highest relevance score first). |
| `rate_limit_sleep` | `0.5` | Seconds to sleep between ATS requests. |
| `notify_webhook` | `""` | Discord webhook URL. Leave empty to disable. **Not yet wired up.** |
| `locations_filter` | `[]` | Case-insensitive location substrings to keep (e.g. `["Remote", "New York", "CA"]`). Empty = all locations. |
| `us_locations_only` | `true` | Drop postings whose location clearly indicates a non-US country/city (e.g. "Sydney, Australia", "Toronto, ON", "Bengaluru, India"). Ambiguous locations ("In-Office", "Remote", "") are kept — see `filters.is_us_or_remote_or_ambiguous`. |
| `skip_vc_boards` | `false` | Set to `true` to skip Tier 2 VC board scraping. |
| `skip_simplifyjobs` | `false` | Set to `true` to skip Tier 4 SimplifyJobs fetch. |

## Source notes

### a16z and Sequoia
Both use the [Consider](https://consider.com) job board platform. The scraper
loads a session cookie from the public page, then calls the private
`/api-boards/search-jobs` endpoint with `internshipOnly: true`. No credentials
required — the session is anonymous and expires per request.

### YC / Work at a Startup
Jobs are listed but **apply URLs require a WAAS account** (they redirect to
`account.ycombinator.com/authenticate`). The listings are included for
discovery; you need to log into [workatastartup.com](https://www.workatastartup.com)
to apply. Posting dates are not exposed by the WAAS search API.

### Khosla Ventures / Founders Fund
Neither has an accessible job board. `jobs.khoslaventures.com` exists but
uses the Getro platform, which requires API authentication. Founders Fund
has no jobs page at all. Both are skipped.

### SimplifyJobs
Fetches `listings.json` from the
[SimplifyJobs/Summer2026-Internships](https://github.com/SimplifyJobs/Summer2026-Internships)
GitHub repo. When the next hiring cycle opens (Summer 2027 repo), update
`LISTINGS_URL` in `scrapers/simplifyjobs.py`. The scraper filters to
`active: true` entries with current/next-year terms.

## Adding companies

Edit `companies.yaml`. **[discovery.md](discovery.md) is the full step-by-step
runbook** for finding a company's ATS and wiring it in — including verification
commands and common pitfalls (squatted boards, Workday site-ids, etc.). The
short version:

Single-slug ATSes need `name`, `slug`, `ats`:
```yaml
- name: Cloudflare
  slug: cloudflare
  ats: greenhouse        # greenhouse | lever | ashby | gem | smartrecruiters
```

Multi-field ATSes use a nested block keyed by the ATS name (no flat `slug`):
```yaml
- name: NVIDIA
  ats: workday
  workday: {tenant: nvidia, dc: wd5, site: NVIDIAExternalCareerSite}
                                # site = internal CxS id, NOT the URL alias;
                                # add host: myworkdaysite for *.myworkdaysite.com

- name: Bayer
  ats: eightfold
  eightfold: {tenant: bayer, domain: bayer.com}

- name: Mastercard
  ats: phenom
  phenom: {host: careers.mastercard.com}
```

Unsupported ATS (iCIMS/Oracle/etc.) or a bespoke site → `ats: direct` with a
`url:` and a comment naming the ATS. If you can't determine the ATS, keep a
best-guess and append `# UNVERIFIED - ATS not auto-identified`.

To find a slug for the simple ATSes:
- Greenhouse: `https://boards.greenhouse.io/{slug}` (API: `boards-api.greenhouse.io/v1/boards/{slug}/jobs`)
- Lever: `https://jobs.lever.co/{slug}`
- Ashby: `https://jobs.ashbyhq.com/{slug}`
- Gem: `https://jobs.gem.com/{slug}`
- SmartRecruiters: `https://api.smartrecruiters.com/v1/companies/{slug}/postings` (case-insensitive)

`load_companies()` in `main.py` only runs entries whose `ats` is in
`ATS_SCRAPERS`; `direct` and unknown-ATS entries are loaded but skipped.
**Always verify a slug returns the right company's jobs before committing it** —
placeholder/squatted boards are common. Entries marked `# unverified` /
`# UNVERIFIED` still need confirmation.

## Project layout

```
companies.yaml           master company list (name, slug/nested config, ats)
config.yaml              filters, limits, runtime settings
discovery.md             runbook: find a company's ATS and add it
ats-additions.md         per-ATS implementation notes (done + backlog)
not-found.md             companies the pipeline can't yet reach
scrapers/
  greenhouse.py          Greenhouse JSON API (Tier 1)
  lever.py               Lever JSON API (Tier 1)
  ashby.py               Ashby JSON API (Tier 1)
  gem.py                 Gem Job Board API (Tier 1)
  smartrecruiters.py     SmartRecruiters Posting API (Tier 1)
  workday.py             Workday CxS API — nested config; myworkdayjobs + myworkdaysite (Tier 1)
  eightfold.py           Eightfold Career Hub API — nested config (Tier 1)
  phenom.py              Phenom /widgets API — nested config (Tier 1)
  vc_boards.py           a16z, Sequoia, YC portfolio boards (Tier 2)
  simplifyjobs.py        SimplifyJobs GitHub fallback (Tier 4)
filters.py               intern/co-op detection, exclusions, relevance scoring
dedup.py                 hash-based deduplication across runs
output.py                markdown + JSON writer
main.py                  orchestrator — runs all scrapers, filters, dedupes, writes output
state/
  seen.json              persistent store of seen posting hashes
output/
  latest.md              most recent run
  YYYY-MM-DD.md          dated archive per run
  all.json               full structured backing store
```

## Automating with GitHub Actions

See the sample workflow in [scraper_spec.md](scraper_spec.md#deployment) for
running this on a schedule (e.g. weekday mornings) and committing results back
to the repo automatically.

## Notes

- A company returning a 404 (bad/changed slug) is skipped silently — verify
  the slug against the URL patterns above and fix it in `companies.yaml`.
- `scraper_spec.md` documents the Ashby endpoint as a `POST` with a JSON
  body; the live API actually wants a plain `GET` with
  `?includeCompensation=false` — `scrapers/ashby.py` uses the working form.
- **Intern detection** (`filters.is_intern_role`) is word-boundary based, so
  titles like "International"/"Internal"/"Internet" are correctly *not* treated
  as intern roles while "Intern(s)", "Internship", "Co-op", "New Grad", and
  "Summer Associate" still match.
- **Workday/Eightfold/Phenom quirks** (see `ats-additions.md` / `discovery.md`):
  Workday needs a browser User-Agent, its `site` differs from the URL alias
  (wrong site → 403), and list dates are relative (approximated); Eightfold
  caps page size at 10 and a few tenants return empty from the apply API;
  Phenom's `/widgets` host must be verified to actually return jobs.
- Each ATS scraper bounds its own work with a `MAX_PAGES` cap, so a single
  high-volume enterprise tenant can't blow up a run.
