# Architecture

How the pipeline is put together, and the reasoning behind the two pieces
worth understanding before you touch the code: bounded concurrent fetching
(semaphores) and automatic company discovery.

For "how do I run this" see [README.md](README.md). For "how do I add a
company or a scraper" see [CONTRIBUTING.md](CONTRIBUTING.md). For per-platform
endpoint details and gotchas see [docs/ats-notes.md](docs/ats-notes.md).

## Pipeline overview

Each run of `main.py` is a straight pipeline: fetch, filter, dedup, write.

```
companies.yaml ──┐
                  ├─▶ Tier 1: ATS scrapers  ──┐
config.yaml    ───┤    (concurrent, bounded)  │
                  ├─▶ Tier 2: VC boards      ─┼─▶ all_postings
                  └─▶ Tier 3: SimplifyJobs   ─┘
                                                │
                              discover.py ◀─────┤ (Tier 2/3 URLs, --discovery)
                                    │           │
                                    ▼           ▼
                          companies.yaml   filters.py
                          (new entries      (intern detection,
                           appended)         exclusions, scoring)
                                                │
                                                ▼
                                           dedup.py
                                    (hash vs state/seen.json)
                                                │
                                                ▼
                                           output.py
                                  (output/latest.md, YYYY-MM-DD.md,
                                   all.json, updated seen.json)
```

Everything downstream of "fetch" operates on the same normalized posting
shape, regardless of which source produced it:

```python
{
    "company": str,
    "title": str,
    "location": str,             # "" if unknown
    "url": str,                  # apply link
    "source": str,                # "greenhouse" | "lever" | "a16z" | ... 
    "posted_date": str | None,   # ISO "YYYY-MM-DD" or None
    "employment_type": str,      # "" if unknown
    "commitment": str,           # "" if unknown
}
```

Every scraper module — one per ATS platform under `scrapers/` — implements
the same contract:

```python
def fetch(company: dict, timeout: float = 15.0) -> list[dict]
```

It takes one `companies.yaml` entry and returns zero or more normalized
postings. Errors are swallowed inside `fetch` and turned into `[]` — a single
bad company or a transient 500 must never take down a run touching hundreds
of others. This uniform contract is what lets `main.py` treat 8 completely
different HTTP APIs (Greenhouse, Lever, Ashby, Gem, SmartRecruiters, Workday,
Eightfold, Phenom) identically in the scheduling code below.

## Concurrency model: semaphore-bounded network I/O

`companies.yaml` has hundreds of companies split across 8 ATS platforms. Two
constraints shape how `run_ats_scrapers()` (in `main.py`) schedules the
requests:

1. **We want it fast.** Fetching hundreds of companies serially, one HTTP
   round-trip at a time, would take many minutes. This is I/O-bound work —
   the process is waiting on network responses, not burning CPU — so it's a
   textbook fit for a thread pool.
2. **We don't want to hammer any single host.** Many companies on the same
   ATS share literal infrastructure — `boards.greenhouse.io` alone serves
   thousands of tenants. Firing 40 simultaneous requests at companies that
   all happen to be Greenhouse-hosted concentrates all that load onto one
   backend and is a good way to get rate-limited or IP-banned, even though
   the *total* request volume across all ATSes is fine.

These two constraints are in tension — "maximize parallelism" vs. "don't
concentrate load" — and the fix is two independent caps:

```python
# main.py
ats_types = {c['ats'] for c in companies}
sems = {ats: threading.Semaphore(max_concurrent_per_ats) for ats in ats_types}

with ThreadPoolExecutor(max_workers=max_workers) as executor:
    futures = {
        executor.submit(_scrape_one_ats, c, ATS_SCRAPERS[c['ats']], sems[c['ats']], rate_limit_sleep): c
        for c in companies
    }
    ...
```

- **`ThreadPoolExecutor(max_workers=40)`** bounds *total* concurrency across
  every company, every ATS, combined. This is the global ceiling.
- **One `threading.Semaphore(max_concurrent_per_ats)` per ATS type**
  (default 3) bounds concurrency *within* a single ATS. A semaphore is
  exactly the right primitive here: it's a counter that blocks a thread from
  proceeding until a slot below the cap is free, which is precisely "at most
  N requests in flight against this host at any moment." Each worker thread
  acquires its ATS's semaphore before making the request and releases it
  (via the `with semaphore:` block in `_scrape_one_ats`) right after —
  including on exception, since it's a context manager.

So with the defaults, up to 40 companies can be in flight globally, but never
more than 3 of them can be hitting `boards.greenhouse.io` at the same instant
— even though dozens of the 40 in-flight companies might be Greenhouse
tenants. Workday, Ashby, Lever, etc. each get their own independent
3-request budget, running in parallel with each other. On top of the
semaphore, each worker also sleeps `rate_limit_sleep` seconds (default 0.5)
after its request completes, as a secondary, gentler throttle independent of
how many workers happen to be racing for a slot.

If you're seeing `429`s from a specific ATS, `max_concurrent_per_ats` in
`config.yaml` is the first knob to turn down — it only affects that one
platform's request rate, not the whole run's throughput.

## Company auto-discovery

`companies.yaml` only covers Tier 1 (direct ATS APIs) — that's a curated
list someone had to add by hand. Tier 2 (VC portfolio boards) and Tier 3
(SimplifyJobs) are different: they're aggregators that surface postings from
companies that may not be in `companies.yaml` at all yet. Every one of those
postings links to an apply URL, and that URL is itself a strong signal of
which ATS the company uses — a URL like
`https://jobs.ashbyhq.com/scale/1234-...` tells you both the platform
(Ashby) and the tenant slug (`scale`) without anyone having to look it up.

`discover.py` mines that signal. When `--discovery` is passed and a Tier 2/3
fetch has run, `main.py` calls
`discover_new_companies(all_postings, COMPANIES_PATH)`, which:

1. Filters to postings whose `source` is `simplifyjobs`, `a16z`, `sequoia`,
   or `yc` — the aggregator tiers, not the already-curated Tier 1 list.
2. Matches each posting's `url` against a table of per-ATS regex patterns
   (`ATS_PATTERNS`) — one for each of Ashby, Greenhouse, Lever, Workday, and
   Gem. A match extracts the identifier: a `slug` for the simple ATSes, or
   `{tenant, dc, site}` for Workday, which encodes all three in its URL
   structure (`https://{tenant}.{dc}.myworkdayjobs.com/{site}/...`).
3. Drops anything whose identifier already exists in `companies.yaml`
   (loaded once via `_load_existing_identifiers`) or was already discovered
   earlier in this same run — so a company with 40 postings in one run
   produces exactly one new entry, not 40.
4. Appends the survivors to `companies.yaml` under an auto-generated
   `# ── Auto-Discovered` section, each tagged `# DISCOVERED` so a human
   reviewing the file (or a PR diff) can immediately tell these weren't
   hand-vetted.

This is deliberately conservative: it only fires on URLs matching one of the
five *known, structurally unambiguous* ATS URL patterns. A company on an
unsupported or bespoke ATS won't produce a URL that matches any pattern, so
it's silently skipped rather than guessed at — discovery only adds companies
it's structurally certain about, not companies it merely suspects. That
certainty is exactly why appending straight to `companies.yaml` without human
review is safe: the alternative failure mode (a wrong guess) essentially
can't happen, unlike the hand-added `# UNVERIFIED` entries, which *are*
guesses and do need a human to confirm before they're trusted.

The effect compounds over time: today's SimplifyJobs listing seeds a
`companies.yaml` entry, and tomorrow's run scrapes that company directly via
its Tier 1 ATS API — faster and more complete than waiting on the aggregator
to keep surfacing it.

Discovery is **opt-in** (`--discovery` / `-d`) despite being safe, because
safe isn't the same as expected: it rewrites a tracked file, and a tool that
leaves unexplained git diffs after a routine run trains people to stop
reading them. Same reasoning as `--check-ats`, which also writes to
`companies.yaml`. Both warn and skip if the tier they depend on isn't
running.

## Filtering and relevance scoring

`filters.py` runs after all tiers have been fetched and merged, so it only
has to reason about the normalized posting shape, not per-source quirks.

The split that matters here is **what the project is** versus **what you
want**. Intern detection is the former: it's hardcoded, because a tool that
can be configured to return non-intern roles isn't this tool. Everything else
is the latter, and lives in the `filters:` block of `config.yaml`, merged
over the module defaults by `resolve_filters()`.

Three independent checks, applied in order in `filter_postings`:

- **Intern detection** (`is_intern_role`, hardcoded) — a single word-boundary
  regex over title/employment_type/commitment. Word-boundary matching
  matters: matching the substring `intern` naively would fire on
  "International" or "Internet," which are common false positives from
  high-volume enterprise ATS search text (Workday's `searchText` param, for
  instance, is a loose substring match, not a real filter).
- **Title exclusion** (`is_excluded`, configurable) — drops titles containing
  a configured term as a whole word. Defaults are seniority levels only
  (`senior`, `staff`, `director`, ...), which occasionally survive the
  intern-keyword match. Adding function terms (`marketing`, `finance`, ...)
  narrows the search further, but that's a personal preference, so it isn't
  the shipped default.
- **Location filtering** (configurable) — an optional substring allowlist
  (`locations_filter`) plus an opt-in US/remote/ambiguous check
  (`is_us_or_remote_or_ambiguous`, off by default) that only drops a posting
  when its location text contains an *unambiguous* non-US signal — a country
  name, a Canadian province code, etc. Anything with no clear signal either
  way is kept rather than guessed away.

Exclusion and scoring share one compiled, `lru_cache`d, regex-escaped
word-boundary matcher (`_term_regex`), so a user-supplied term list gets the
same matching semantics as the built-in intern patterns — `lead` doesn't fire
on "Leadership", `sales` doesn't fire on "Salesforce" — without the user
needing to know any regex.

Postings that pass all three are annotated with a `relevance_score`: a count
of distinct configured keywords matched in the title. This is used for
*ranking*, never filtering. A generic "Software Engineering Intern" scoring 0
is still shown, just under "Other Intern Roles" rather than at the top.

## Deduplication and state

`dedup.py` hashes each posting on `company|title|location` (case-folded) and
compares against `state/seen.json`, a flat set of hashes accumulated across
every run. A posting is "new" only if its hash isn't already in that set.

`state/seen.json` is gitignored, so this state is **per-device**: a fresh
clone has no history and treats every posting as new on its first run. That's
intentional — "new since last run" is a per-person notion, and one person's
seen-set is meaningless to anyone else.

## Output

`output.py` writes three things per run: `output/latest.md` (this run's new
postings, grouped into relevance bands), a dated archive copy
(`output/YYYY-MM-DD.md`, or `-N` suffixed if the script runs more than once
in a day), and `output/all.json`, a deduplicated-by-id accumulation of every
posting the pipeline has ever seen — the full structured backing store, in
case the markdown report isn't the format you need.

`--check-ats` additionally writes `output/ats-health.md`: which companies
errored, which returned zero jobs, and which are still flagged
`# UNVERIFIED`. That report is the source of "what needs fixing in
`companies.yaml`" — it's generated rather than hand-maintained, so it can't
drift from the data the way a checked-in list does.

The whole `output/` directory is gitignored, for the same reason as
`state/`: these are one person's results, not repository content.

## Scope

`ats: direct` exists as a classification in `companies.yaml` and means "known
but not scraped" — the entry is loaded and skipped. Companies land there when
they run an ATS with no public API, or a fully custom career site.

Writing bespoke per-company scrapers to reach them is out of scope. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the reasoning; the practical upshot
for the architecture is that every module under `scrapers/` targets a
*platform* shared by many companies, never a single company. That's what
makes the uniform `fetch(company)` contract possible in the first place.
