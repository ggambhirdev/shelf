# Contributing

There are two main ways to contribute,
in rough order of how often they're needed:

1. **Add companies** to `companies.yaml` (no Python required)
2. **Add a scraper** for a new ATS or a bespoke career site (Python)

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp config.example.yaml config.yaml
```

Run it end-to-end with `python main.py`.

---

## Path 1 — Add companies

The full runbook is **[discovery.md](discovery.md)** — read it; it covers how to
find a company's ATS, the exact verification commands, and the common pitfalls.
The short version:

1. Figure out which ATS the company uses and the config values (slug, or the
   nested `workday`/`eightfold`/`phenom` block).
2. **Verify it returns the *right* company's jobs** before adding — placeholder /
   squatted boards are common (a 1-posting "Test" board named `uber` is not Uber).
   Check both the company name in the response and a plausible job count.
3. Add the entry to `companies.yaml` (keep the file's existing grouping/style).
4. Smoke-test just that company:
   ```bash
   python3 -c "import main; from main import ATS_SCRAPERS as A; \
     c=[x for x in main.load_companies() if x['name']=='<NAME>'][0]; print(len(A[c['ats']](c)),'jobs')"
   ```
5. If you resolved a company listed in [not-found.md](not-found.md), remove it
   from that doc (and drop any `# UNVERIFIED` flag on its entry).
6. Open a PR. Mention the job count you saw so a reviewer can sanity-check.

If you can't pin down the ATS, it's fine to leave a best guess with a
`# UNVERIFIED - <what you found>` comment rather than a wrong confident value.

Good places to find candidates: the **UNVERIFIED** list in `not-found.md`
(companies whose ATS we couldn't auto-detect) — many just need someone to open
the careers page and read the embed.

---

## Path 2 — Add a scraper

Two flavors:

### A new supported ATS (a platform several companies share)
Most valuable when several `direct`/UNVERIFIED companies share a backend.
See `ats-additions.md` for the backlog (e.g. iCIMS, Oracle Recruiting Cloud)
and the per-ATS research notes.

1. Create `scrapers/<ats>.py` — copy an existing one (they're ~60–90 lines).
   Implement:
   ```python
   def fetch(company: dict, timeout: float = 15.0) -> list[dict]: ...
   ```
   Return a list of normalized dicts; **swallow all errors to `[]`** (one bad
   company must not halt a run over hundreds). Each dict:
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
   Conventions to follow: paginate but cap with a `MAX_PAGES` constant so one
   high-volume tenant can't blow up a run; reuse the shared `USER_AGENT` from
   `scrapers/__init__.py` (don't hardcode your own); read multi-field config
   from a nested block (`company["<ats>"]`) rather than overloading `slug`.
2. Register it in `main.py`: add the import, an entry in `ATS_SCRAPERS`, and a
   label in `source_labels`.
3. Add a short section to `ats-additions.md` (endpoint, auth, dates, gotchas).
4. Wire up a few verified companies in `companies.yaml`.

### A bespoke (single-company) scraper — Tier 3
For custom career sites with no standard ATS (HFT shops, some big tech). These
go in a `scrapers/direct.py` (one function per company) — **not yet built**;
see the priority list in `not-found.md` (P1 = highest value: HFT/Quant, bespoke
big tech, SpaceX, Tesla). Same `fetch`-style contract and normalized output.
Note these are HTML-scrape-fragile — keep them best-effort and isolated so a
layout change only breaks that one company.

> Before writing a bespoke scraper, run the detect-and-extract recipe in
> `discovery.md` — several "bespoke-looking" sites are actually a standard ATS
> behind a custom domain and just need a `companies.yaml` entry instead.

---

## PR checklist

- [ ] `python3 -c "import yaml; yaml.safe_load(open('companies.yaml'))"` passes
- [ ] New/changed companies verified live (state the job count in the PR)
- [ ] New code: `python3 -m py_compile main.py scrapers/*.py filters.py` clean
- [ ] Errors handled gracefully (no exception escapes `fetch`)
- [ ] Relevant docs updated (`not-found.md`, `ats-additions.md`) if applicable
- [ ] Matches the style of the surrounding code/data
