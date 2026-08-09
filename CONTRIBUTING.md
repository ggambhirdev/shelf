# Contributing

There are two main ways to contribute, in rough order of how often they're needed:

1. **Add companies** to `companies.yaml` (no Python required)
2. **Add a scraper** for a new ATS platform (Python)

[docs/github-issues.md](docs/github-issues.md) tracks the current backlog if
you'd rather pick something up than find your own.

## Scope

This project is an aggregator: it reads from many sources and merges the
results. Each source module under `scrapers/` targets an **ATS platform**
shared by many companies — Greenhouse, Workday, Phenom — never a single
company. Those platforms expose public, no-auth job APIs meant to be read by
third parties.

Bespoke single-company scrapers are **out of scope**. Reaching a company that
runs a fully custom career site means reverse-engineering a private backend,
which sits in much greyer terms-of-service territory and breaks the moment
they redeploy. Companies like that are marked `ats: direct` in
`companies.yaml`: known, loaded, and deliberately skipped.

If a `direct` company turns out to run a supported ATS behind a custom domain,
migrating it is one of the most valuable contributions available — that's a
config change, not a new scraper.

[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) has the full reasoning, including
the rate-limiting rules your scraper must respect and why we send a browser
User-Agent. Read it before contributing a scraper.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e '.[dev]'            # runtime deps + pytest
cp config.example.yaml config.yaml
```

Or with [uv](https://docs.astral.sh/uv/):

```bash
uv sync --extra dev
cp config.example.yaml config.yaml
```

Dependencies live in `pyproject.toml`; `uv.lock` pins them.

Run the pipeline end-to-end with `python main.py`, and the tests with
`pytest`. To check whether a company is already listed:

```bash
grep -i '^- name:.*cloudflare' companies.yaml
```

---

## Path 1 — Add companies

**[docs/discovery.md](docs/discovery.md) is the full runbook** — how to
identify a company's ATS, the exact verification commands, and the pitfalls.
Read it. The short version:

### 1. Find the ATS and its config values

Single-slug ATSes need `name`, `slug`, `ats`:

```yaml
- name: Cloudflare
  slug: cloudflare
  ats: greenhouse        # greenhouse | lever | ashby | gem | smartrecruiters
```

Multi-field ATSes use a nested block keyed by the ATS name, with no flat
`slug`:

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

To find a slug for the simple ATSes:

- Greenhouse: `https://boards.greenhouse.io/{slug}` (API: `boards-api.greenhouse.io/v1/boards/{slug}/jobs`)
- Lever: `https://jobs.lever.co/{slug}`
- Ashby: `https://jobs.ashbyhq.com/{slug}`
- Gem: `https://jobs.gem.com/{slug}`
- SmartRecruiters: `https://api.smartrecruiters.com/v1/companies/{slug}/postings` (case-insensitive; the others are case-sensitive)

Unsupported ATS (iCIMS, Oracle, …) or a genuinely custom career site →
`ats: direct` with a `url:` and a comment naming the ATS. If you can't pin
down the ATS at all, leave a best guess with a
`# UNVERIFIED - <what you found>` comment rather than a confident wrong value.

### 2. Verify it returns the *right* company's jobs

Placeholder and squatted boards are common — a 1-posting "Test" board named
`uber` is not Uber. Check both the company name in the response and a
plausible job count.

### 3. Add the entry and smoke-test it

Keep `companies.yaml`'s existing grouping and style. Then:

```bash
python3 -c "import main; from main import ATS_SCRAPERS as A; \
  c=[x for x in main.load_companies() if x['name']=='<NAME>'][0]; print(len(A[c['ats']](c)),'jobs')"
```

### 4. Open a PR

Mention the job count you saw so a reviewer can sanity-check it. If you
resolved a company that was `# UNVERIFIED` or `direct`, drop the flag.

### Where to find candidates

Run `python main.py --check-ats`. It writes `output/ats-health.md` listing
every company that errored, returned zero jobs, or is still flagged
`# UNVERIFIED`. Those are the entries that need a human. Many just need
someone to open the careers page and read the embed.

---

## Path 2 — Add a new ATS platform

Most valuable when several `direct`/UNVERIFIED companies share a backend.
[docs/ats-notes.md](docs/ats-notes.md) has the per-platform research notes,
and [docs/github-issues.md](docs/github-issues.md) has the backlog.

1. Create `scrapers/<ats>.py` — copy an existing one, they're ~60–90 lines.
   Implement:

   ```python
   def fetch(company: dict, timeout: float = 15.0) -> list[dict]: ...
   ```

   Return a list of normalized dicts and **swallow all errors to `[]`** — one
   bad company must not halt a run over hundreds. Each dict:

   ```python
   {
     "company": company["name"],
     "title": ...,            # str, required
     "location": ...,         # str, "" if unknown
     "url": ...,              # apply URL
     "source": "<ats>",
     "posted_date": ...,      # ISO "YYYY-MM-DD" or None
     "employment_type": ...,  # str, "" if unknown
     "commitment": "",
   }
   ```

   Conventions: paginate but cap with a `MAX_PAGES` constant so one
   high-volume tenant can't blow up a run; reuse the shared `USER_AGENT` from
   `scrapers/__init__.py` rather than hardcoding your own; read multi-field
   config from a nested block (`company["<ats>"]`) rather than overloading
   `slug`. Public, unauthenticated endpoints only — no API keys, no login,
   nothing behind an auth wall.

2. Register it in `main.py`: the import, an entry in `ATS_SCRAPERS`, and a
   label in `source_labels`.
3. Add a section to [docs/ats-notes.md](docs/ats-notes.md) — endpoint, auth,
   dates, gotchas.
4. Wire up a few verified companies in `companies.yaml`.

A new ATS module is automatically covered by the semaphore-bounded concurrency
in `main.py` — see
[ARCHITECTURE.md](ARCHITECTURE.md#concurrency-model-semaphore-bounded-network-io)
if you're curious how that scheduling works, but you don't need to touch it.

> Before assuming a company needs a new ATS module, run the detect-and-extract
> recipe in [docs/discovery.md](docs/discovery.md) — several
> "unsupported-looking" sites are a standard ATS behind a custom domain and
> just need a `companies.yaml` entry instead.

---

## Tests

```bash
pytest
```

`filters.py`, `dedup.py`, and `discover.py` are pure functions with no network
calls, so they're covered directly. `tests/test_companies_yaml.py` validates
the whole company list — schema, required keys per ATS, and duplicate slugs.
None of the tests hit the network, so the suite runs in about a second.

If you're changing filter behavior, add a case to `tests/test_filters.py`
showing the title you expect to be kept or dropped. Behavior changes that
aren't covered by a test tend to get silently reverted later.

## CI

Two workflows run on pull requests:

- **`ci.yml`** — tests and a compile check, on every PR and every push to
  `main`.
- **`companies.yml`** — on PRs touching `companies.yaml`: schema validation,
  then a non-blocking live check that fetches only the entries your PR changed
  and comments the job counts. The live job is allowed to fail — ATS endpoints
  go down, and that shouldn't block a docs typo fix.

There's deliberately no scheduled-run workflow. See the Scheduling section in
the [README](README.md#scheduling).

## Licensing of contributions

This project is [Apache 2.0](LICENSE). Under section 5, anything you
intentionally submit for inclusion is licensed under those same terms unless
you say otherwise in writing.

## PR checklist

- [ ] `pytest` passes
- [ ] New/changed companies verified live — state the job count in the PR
- [ ] Errors handled gracefully (no exception escapes `fetch`)
- [ ] Relevant docs updated ([docs/ats-notes.md](docs/ats-notes.md)) if applicable
- [ ] Matches the style of the surrounding code/data
