# Shelf: an open source internship aggregator and finder

Aggregates internship/co-op postings from ATS platform APIs and public job
boards, filters them to the roles you actually care about, deduplicates
against previous runs, and writes a Markdown report plus a structured JSON
backing store.

It's built to be run repeatedly: each run reports only what's *new* since the
last one, so a daily run is a short list rather than the same few hundred
postings again.

It works by making automated HTTP requests to public, unauthenticated job
endpoints on your behalf - mostly documented ATS APIs, plus a small amount of
HTML parsing for the VC boards. It has built-in rate limiting and never
touches anything behind a login. See [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
for exactly what it does and doesn't do.

Sources covered:

- **Tier 1**: direct ATS APIs, per company from `companies.yaml`:
Greenhouse, Lever, Ashby, Gem, SmartRecruiters, Workday, Eightfold, Phenom
- **Tier 2**: VC portfolio boards: a16z, Sequoia Capital, YC/WorkAtAStartup
- **Tier 3**: SimplifyJobs GitHub repo (community-maintained)

New companies found in Tier 2/3 postings can be auto-discovered from their
apply URLs and appended to `companies.yaml`, so they get fetched directly on future runs. 
That feature is opt-in via the `--discovery` flag.

## Setup

Requires Python 3.10+.

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
cp config.example.yaml config.yaml
```

Or with [uv](https://docs.astral.sh/uv/), which will use the checked-in
`uv.lock`:

```bash
uv sync
cp config.example.yaml config.yaml
```



## Running

```bash
python main.py
```

A progress bar and summary counts print to the terminal. Results land in
`output/latest.md`.

Run only some tiers with `--tier`:

```bash
python main.py --tier vc            # VC boards only (fast — no per-company ATS requests)
python main.py --tier vc simplify   # skip the slow ATS scrape
python main.py --tier ats           # ATS companies only
```


| Tier                  | Flag       | Sources                                                       |
| --------------------- | ---------- | ------------------------------------------------------------- |
| Tier 1 — direct ATS   | `ats`      | Companies in `companies.yaml` via Greenhouse/Lever/Ashby/etc. |
| Tier 2 — VC boards    | `vc`       | a16z, Sequoia, YC/WorkAtAStartup                              |
| Tier 3 — SimplifyJobs | `simplify` | Community-maintained GitHub listing                           |


The `skip_vc_boards` and `skip_simplifyjobs` config flags apply on top of
`--tier`. `--tier vc` does nothing if `skip_vc_boards: true`.


| Flag                | What it does                                                                                                                                                                 |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-t`, `--tier`      | Which tiers to run (default: all three)                                                                                                                                      |
| `-c`, `--check-ats` | Write `output/ats-health.md` — companies that errored, returned zero jobs, or are unverified — and mark them `unresponsive: true` in `companies.yaml`. Needs the `ats` tier. |
| `-d`, `--discovery` | Append newly-discovered companies from `vc`/`simplify` apply URLs to `companies.yaml`. Needs one of those tiers.                                                             |


Both `--check-ats` and `--discovery` write to tracked files, so neither runs
by default — a normal run leaves your working tree clean.

### Scheduling

A scheduled-run workflow is deliberately omitted from this repository, as filter configurations and seen postings are per-person.
Run it on a cron job on your own machine, or add a private scheduled workflow in your own fork.

### Output

- `output/latest.md`: this run's new postings, grouped by relevance
(High Relevance / Relevant / Other Intern Roles), each with company, title,
location, apply link, and posting date.
- `output/YYYY-MM-DD.md`: a dated archive copy of the same report.
- `output/all.json`: every posting ever seen (id, company, title,
location, url, source, posted_date, seen_date, relevance_score).
Accumulates across runs, deduplicated by id.
- `state/seen.json`: hash store used for deduplication.

`output/` and `state/` are both your own results and thus gitignored. 
A fresh clone treats every posting as new on its first run.

## Configuration (`config.yaml`)


| Key                         | Default         | Description                                                                                                                                                                                     |
| --------------------------- | --------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `recency_days`              | `21`            | Only keep postings whose `posted_date` is within the last N days. Postings with no parseable date are kept.                                                                                     |
| `max_results_per_run`       | `200`           | Cap on how many new postings are written per run (highest relevance score first).                                                                                                               |
| `rate_limit_sleep`          | `0.5`           | Seconds to sleep between ATS requests.                                                                                                                                                          |
| `skip_vc_boards`            | `false`         | Set to `true` to skip Tier 2 VC board scraping.                                                                                                                                                 |
| `skip_simplifyjobs`         | `false`         | Set to `true` to skip Tier 3 SimplifyJobs fetch.                                                                                                                                                |
| `simplifyjobs_listings_url` | Summer2026 repo | The SimplifyJobs `listings.json` to fetch. The repo changes each hiring cycle, so repoint this when the next one opens; empty = built-in default.                                               |
| `max_workers`               | `40`            | Total thread pool size across all ATS scraping.                                                                                                                                                 |
| `max_concurrent_per_ats`    | `3`             | Max simultaneous requests to any one ATS platform (e.g. all Greenhouse-hosted companies share this cap). See [ARCHITECTURE.md](ARCHITECTURE.md#concurrency-model-semaphore-bounded-network-io). |


Getting `429`s? Turn `max_concurrent_per_ats` down first — it throttles only
the offending platform, not the whole run.

### Filters (`filters:` block)

What counts as an intern/co-op role is hardcoded in `filters.py`, 
as that's the premise of the project.
 Which of those roles you want is not, and lives under
`filters:`. Any key you omit falls back to the `DEFAULT_*` values in
`filters.py`.


| Key                   | Default         | Description                                                                                                                                                                                                                                                                                                         |
| --------------------- | --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `exclude_title_terms` | seniority terms | Drop any title containing one of these **as a whole word**: `senior`, `staff`, `principal`, `lead`, `manager`, `director`, `vp`, `vice president`, `head of`, `executive`. Add function terms (`marketing`, `sales`, `finance`, …) to narrow further.                                                               |
| `relevant_keywords`   | broad SWE set   | Each whole-word match adds 1 to a posting's `relevance_score`, which drives sort order and the report's relevance bands. Scoring never drops a posting: a score of 0 still appears under "Other Intern Roles".                                                                                                      |
| `locations_filter`    | `[]`            | Case-insensitive location substrings to keep (e.g. `["Remote", "New York", "CA"]`). Empty = all locations.                                                                                                                                                                                                          |
| `us_locations_only`   | `false`         | Drop postings whose location clearly indicates a non-US country/city (e.g. "Sydney, Australia", "Toronto, ON"). Ambiguous locations that don't indicate anything are kept. The country/city lists behind this are a hand-maintained heuristic, not a geo classifier; prefer `locations_filter` for non-US searches. |


Matching for both term lists is case-insensitive and word-boundary based.

`[examples/infra.yaml](examples/infra.yaml)` is an example of a narrower profile tuned for
US infrastructure/systems internships: it scores infra terms above general SWE
and excludes non-engineering functions outright. Copy its `filters:` block
over the one in your `config.yaml` to use it.

## Documentation


| Doc                                      | What's in it                                                          |
| ---------------------------------------- | --------------------------------------------------------------------- |
| [CONTRIBUTING.md](CONTRIBUTING.md)       | Adding companies, adding a new ATS, project scope, PR process         |
| [ARCHITECTURE.md](ARCHITECTURE.md)       | Pipeline design: concurrency model, auto-discovery, filtering, output |
| [docs/discovery.md](docs/discovery.md)   | Runbook: identify a company's ATS and wire it in                      |
| [docs/ats-notes.md](docs/ats-notes.md)   | Per-platform endpoints, auth, date handling, gotchas                  |
| [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) | Scraping scope and responsible use; community conduct                 |




## Contributing

Adding companies to `companies.yaml` needs no Python and is the most useful
thing you can do here. See [CONTRIBUTING.md](CONTRIBUTING.md) for more information.

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for attribution
requirements.