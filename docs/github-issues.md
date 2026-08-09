# Issue drafts

Staging file for issues to open once the public repo exists. Each block below
is one issue: title, suggested labels, body. Copy them over and delete this
file — it's scaffolding, not documentation.

Suggested label set to create first: `good first issue`, `help wanted`,
`no-code`, `ats`, `bug`, `docs`, `chore`, `meta`.

---

## 1. Add companies

**Labels:** `good first issue`, `help wanted`, `no-code`

The standing task, and the most useful thing to do here. `companies.yaml` is
908 verified entries; it should be more.

165 entries were pruned before release — everything that had been flagged
`# UNVERIFIED` (a guessed slug, never confirmed) or `unresponsive: true`
(errored or returned zero jobs). A verified-only list is a better starting
point than a large list where a fifth of it is wrong, but plenty of those
companies do run a supported ATS and just need someone to find the right
slug.

This needs no Python. [`docs/discovery.md`](discovery.md) is the full runbook:
how to identify a backend from a careers page, the exact verification
commands, and the pitfalls (squatted boards, Workday site-ids).

Good sources of candidates: `output/ats-health.md` after a
`python main.py --check-ats` run, the SimplifyJobs listings, and any company
you're personally applying to that isn't in the list.

Include the job count you saw in the PR so a reviewer can sanity-check it.

---

## 3. Migrate `ats: direct` companies to a supported ATS

**Labels:** `help wanted`, `no-code`, `ats`

`ats: direct` means "we know about this company but can't scrape it" — the
entry is loaded and skipped. Some are on a supported ATS behind a custom
domain and just need the right config values, not new code.

Currently there's one (Lattice Semiconductor, on iCIMS), but the count grows
as unverified entries get resolved, so this stays open as a standing task.
Run the detect-and-extract recipe in [`docs/discovery.md`](discovery.md)
against a `direct` entry; if it turns out to be
Workday/Eightfold/Phenom/Greenhouse/etc., convert it.

Note that bespoke per-company scrapers are out of scope — see
[CONTRIBUTING.md](../CONTRIBUTING.md). This issue is about migrating companies
*to* supported platforms, not writing new backends.

---

## 3a. Review the duplicate-name warnings in `companies.yaml`

**Labels:** `good first issue`, `no-code`, `chore`

`python scripts/validate_companies.py` emits 12 warnings. Two kinds, both
needing a human to look at a live board:

**Case-only slug variants on Ashby** — `Commure`/`commure`, `Etched`/`etched`,
`Lambda`/`lambda`, `Perplexity`/`perplexity`, `k-ID`/`k-id`. Ashby slugs are
case-sensitive, so both *could* exist, but almost certainly one of each pair
is dead. Fetch both and drop whichever returns nothing.

**Same name, two entries** — Adobe, Arizona State University, Commure,
Integra FEC, k-ID, Tenstorrent, Visa. Sometimes legitimate: Adobe is on both
Phenom and Workday, and Visa on both SmartRecruiters and Workday, which means
duplicate postings in the report rather than a wrong slug. Worth deciding
which backend is authoritative per company and dropping the other.

---

## 3b. Add live verification to the companies CI job

**Labels:** `enhancement`, `ci`

`scripts/check_changed_companies.py` currently reports job counts for changed
entries into the workflow summary. Two follow-ups:

1. Post the results as a **PR comment** rather than only the job summary, so
   a reviewer sees them without clicking through. Needs
   `permissions: pull-requests: write` and `actions/github-script`.
2. Verify the returned postings actually belong to the company — Greenhouse
   returns `company_name` in each job, so a slug pointing at the wrong
   company can be caught automatically instead of by eye. That's the exact
   failure mode that put Lattice Semiconductor on Lattice's HR-software
   board.

---

## 4. Fix `SOURCE_LABELS` coverage in `output.py`

**Labels:** `bug`, `good first issue`

`output.SOURCE_LABELS` only maps greenhouse, lever, ashby, a16z, sequoia, yc,
and simplifyjobs. Postings from **gem, smartrecruiters, workday, eightfold,
and phenom** fall through to the raw lowercase `source` value, so reports
render "workday" instead of "Workday".

`main.py` maintains a second, complete label map for the run-summary header
line, which is why this hasn't been obvious. The two should be one map in one
place — probably `output.py`, imported by `main.py`.

---

## 7. Add a Comeet scraper

**Labels:** `ats`, `help wanted`

Difficulty ~5/10. Low priority — only one company in the current list uses it.

- **Endpoint:** `GET https://www.comeet.co/careers-api/2.0/company/{uid}/positions?token={token}`
  returns clean JSON **once you have the pair.**
- **Auth:** none; the token acts as the key.
- **The catch:** the URL path segment visible on the careers page (e.g.
  Cyera's `17.008`) is *not* the token. The real `uid` + `token` are embedded
  in the careers page JS and have to be scraped once per company via regex.

That per-company scrape step is the reason this is a 5 rather than a 2. Worth
doing only if several Comeet companies show up.

---

## 8. Investigate iCIMS support

**Labels:** `ats`, `help wanted`, `research`

Difficulty ~8/10, and probably shouldn't be built.

- **No public JSON.** Every `/jobs/search?...&format=json` variant probed 404s.
- Public iCIMS portals are server-rendered HTML or iframes; the real iCIMS API
  is authenticated with a customer ID and credentials we don't have.
- The only options are parsing HTML search-result pages or using the RSS feed
  where a tenant enables it. Brittle, per-tenant HTML differences, anti-bot
  prone.

Per-company HTML scraping is out of scope for this project, so unless someone
finds a documented public endpoint, iCIMS companies stay `ats: direct`. Filed
so the research isn't repeated.
