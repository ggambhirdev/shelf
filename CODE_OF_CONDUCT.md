# Code of Conduct

This file covers two things: how the project treats the services it reads
from, and how contributors treat each other.

---

# Part 1 — Scope and responsible use

This project makes automated HTTP requests to third-party job endpoints. The
ethics of that are a design constraint, not an afterthought, so they're
written down here rather than left to each contributor's judgment.

## What this actually is

The project is called an *aggregator* rather than a *scraper*, and that isn't
a euphemism, it's what the code does. Of the twelve sources:

- **Eight** are ATS platform JSON APIs (Greenhouse, Lever, Ashby, Gem,
  SmartRecruiters, Workday, Eightfold, Phenom). The first five are documented
  for third-party use.
- **One** downloads a JSON file from a public GitHub repo (SimplifyJobs).
- **Three** are VC job boards (a16z, Sequoia, YC), and these are the only ones
  involving actual HTML parsing — a regex over the public page to pull a CSRF
  token, then a JSON call. See the section on them below.

So it's overwhelmingly API consumption with one small parsing step. But the
distinction is about accuracy, not respectability: "scraper" is not a slur,
and nothing below would change if the word were kept. What matters is the
behavior, which is documented in full here precisely so the name doesn't have
to carry that weight.

## The line this project draws

**Only public, unauthenticated endpoints.** Every source here returns the
same data an anonymous person with a browser would see on the public careers
page. Nothing in this repository logs in, holds a credential, uses an API
key, or reads anything a visitor couldn't.

**Never past an auth wall.** Where authentication begins, this project stops.
Y Combinator's Work at a Startup is the clearest example: its search results
are public and we read them, but the apply URLs require a WAAS account, so we
surface the listing and link out. We don't try to get behind that.

**Platforms, not companies.** Every scraper targets an ATS platform used by
many companies — Greenhouse, Lever, Workday — not a single company's bespoke
career site. Platform APIs are built to be read by third parties; a
particular company's private site backend is not.

**Rate limiting is not optional.** See below.

**No personal data.** Job postings only: title, location, apply URL, date.
The pipeline never touches applicant data, recruiter contact details, or
anything about a person.

## Rate limiting

Two independent caps in `main.py`, because "don't hammer anyone" and "finish
on time" pull in opposite directions:

- A global `ThreadPoolExecutor(max_workers=40)` bounds total in-flight
  requests across every company and platform.
- A `threading.Semaphore(max_concurrent_per_ats)` **per ATS platform**
  (default 3) bounds concurrency against any one host. This is the one that
  matters ethically: hundreds of companies share `boards.greenhouse.io`, so
  without a per-platform cap a "reasonable" global limit still concentrates
  every request onto one backend.

On top of both, each worker sleeps `rate_limit_sleep` (default 0.5s) after
its request. Every scraper that paginates also caps its own request count with
a `MAX_PAGES` constant, so a single high-volume tenant can't turn into
thousands of requests. The rest return everything in one response and need no
cap.

If you're contributing a scraper: don't remove these, don't work around them,
and don't raise the defaults in a PR. If you're running it: turning
`max_concurrent_per_ats` **down** is always fine. Turning it up is on you.

## Why we send a browser User-Agent

`scrapers/__init__.py` sets a Chrome User-Agent for every request. This
deserves an explicit explanation, because UA spoofing is often a red flag.

Workday's CxS API returns **403 to a bare `python-requests/x.y` UA** on
endpoints that are otherwise completely public and unauthenticated. The same
URL, same data, no credentials, except the only difference is the header. It's a
blunt default filter, not an access control, and the data behind it is the
company's public job listings.

So: this is a compatibility header, not an attempt to evade a restriction. We
don't rotate UAs, don't randomize them, don't use proxy pools, don't solve
CAPTCHAs, and don't retry aggressively against anything that rejects us. One
honest, static, current UA, centralized in one place so it can be updated —
and overridable with the `USER_AGENT` environment variable.

If a source ever blocks this project deliberately and identifiably, the
correct response is to remove that source, not to disguise the client.

## On the VC boards specifically

The Tier 2 scrapers (`scrapers/vc_boards.py`) are the closest thing here to a
grey area, so here's the reasoning in full.

a16z and Sequoia both run on [Consider](https://consider.com). The scraper
loads the public jobs page, extracts a CSRF token from the HTML, and POSTs to
`/api-boards/search-jobs`. Extracting a token can *look* like circumvention,
so it's worth being precise about what it is and isn't:

- **The token is not a credential.** It's served to every anonymous visitor
  in the page HTML. It grants no access an ordinary reader doesn't have, and
  there's no account behind it.
- **CSRF tokens defend against a different threat.** They exist to stop a
  third-party site from making authenticated requests using a logged-in
  victim's cookies. A server-side script fetching its own token, with no
  victim and no session to hijack, isn't the attack they prevent.
- **We request less, not more.** Both boards are queried with
  `internshipOnly: true`, so the scraper pulls a narrow slice rather than the
  whole board a human would page through.
- **The data is identical to the rendered page.** No hidden fields, no
  privilege escalation, nothing not already displayed publicly.

## Your responsibility

This project makes it easy to send a lot of requests to a lot of services.
Terms of service vary by source, change without notice, and are an agreement
between **you** and the operator — not between the operator and this
repository.

You're responsible for the sources you enable and the rate you run at, and
for any companies or platforms you add. See [LICENSE](LICENSE) for the terms
this software is provided under.


---

# Part 2 — Community conduct

## Our pledge

We pledge to make participation in this project a harassment-free experience
for everyone, regardless of age, body size, visible or invisible disability,
ethnicity, sex characteristics, gender identity and expression, level of
experience, education, socio-economic status, nationality, personal
appearance, race, religion, or sexual identity and orientation.

## Standards

Things that help:

- Being kind and patient, especially with first-time contributors
- Accepting constructive feedback gracefully
- Assuming good faith when a PR gets something wrong
- Focusing on what's best for people using the project

Things that don't:

- Sexualized language or imagery, or unwelcome sexual attention
- Trolling, insults, derogatory comments, personal or political attacks
- Public or private harassment
- Publishing others' private information without explicit permission

Most contributions here are someone adding a company slug they verified by
hand, often while job-hunting and stressed. Review accordingly.

## Enforcement

Report unacceptable behavior by opening an issue, or privately to the
maintainer if that's not appropriate. Maintainers will remove, edit, or
reject comments, commits, code, and other contributions that violate this
Code of Conduct, and may temporarily or permanently ban any contributor for
behavior they deem inappropriate.

## Attribution

Part 2 is adapted from the [Contributor Covenant](https://www.contributor-covenant.org),
version 2.1.
