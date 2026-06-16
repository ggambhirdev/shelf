# Discovery runbook — adding companies to the scraper

A step-by-step guide for an agent (or human) to take a company name and either
**wire it into `companies.yaml`** with the correct ATS, or **classify it** as
unsupported/bespoke/UNVERIFIED. Follow the steps in order; stop at the first that
succeeds.

> Golden rule: **never add a slug you haven't verified returns the right
> company's jobs.** Squatted/placeholder boards are common (e.g. a SmartRecruiters
> board named `uber` with one "Test UAT" posting is *not* Uber). Always check
> both the **company name** in the response and a **plausible job count**.

---

## 0. Background

`companies.yaml` is the source of truth. Each entry is consumed by `main.py`'s
`load_companies()`, which keeps only entries whose `ats` is in `ATS_SCRAPERS`
(currently: greenhouse, lever, ashby, gem, smartrecruiters, workday, eightfold,
phenom). Each scraper is a module in `scrapers/` exposing
`fetch(company: dict) -> list[dict]`.

### Schema

Single-slug ATSes:
```yaml
- name: Cloudflare
  slug: cloudflare
  ats: greenhouse        # greenhouse | lever | ashby | gem | smartrecruiters
```

Multi-field ATSes use a nested block keyed by the ATS name:
```yaml
- name: NVIDIA
  ats: workday
  workday:
    tenant: nvidia
    dc: wd5                       # datacenter: wd1 / wd3 / wd5 / wd12 / wd103 ...
    site: NVIDIAExternalCareerSite  # internal CxS id — NOT the URL alias
    # host: myworkdaysite          # optional; only for *.myworkdaysite.com tenants (e.g. Snap)

- name: Bayer
  ats: eightfold
  eightfold:
    tenant: bayer                 # the {tenant}.eightfold.ai subdomain
    domain: bayer.com             # the ?domain= query value

- name: Mastercard
  ats: phenom
  phenom:
    host: careers.mastercard.com  # the host that serves POST /widgets
```

Unsupported ATS or bespoke site:
```yaml
- name: Lacework
  slug: lacework
  ats: direct  # Oracle Recruiting Cloud (unsupported)
  url: https://careers.lacework.com
```

Can't determine the ATS: keep a best-guess `ats`/`slug` and append a comment:
```yaml
  ats: greenhouse  # UNVERIFIED - ATS not auto-identified
```

---

## 1. Try the supported single-slug ATSes (fast, no auth)

Generate slug candidates: the obvious slug, plus `name` lowercased with spaces
removed, with hyphens, and common suffixes (`inc`, `hq`, `labs`, `careers`). Try
each against all four JSON APIs. Stop on the first that returns **>0 jobs for the
right company**.

```bash
S=<candidate>
curl -s "https://boards-api.greenhouse.io/v1/boards/$S/jobs"   | head -c 300   # greenhouse
curl -s "https://api.lever.co/v0/postings/$S?mode=json"        | head -c 300   # lever
curl -s "https://api.ashbyhq.com/posting-api/job-board/$S"     | head -c 300   # ashby
curl -s "https://api.gem.com/job_board/v0/$S/job_posts/"       | head -c 300   # gem
curl -s "https://api.smartrecruiters.com/v1/companies/$S/postings?limit=2" | head -c 400  # smartrecruiters
```

Verification checklist:
- Greenhouse/Ashby: confirm titles look like the company's roles.
- Lever: returns a JSON array; `[]` means the board is empty/wrong.
- SmartRecruiters: read `content[0].company.name` **and** `totalFound`. A real
  primary board has dozens+; `totalFound: 1` with a "Test"/generic title = reject.
- SmartRecruiters slugs are case-insensitive; greenhouse/lever/ashby are not.

Known slug quirks seen in practice: real slugs often differ from the obvious one
— `tenableinc`, `dbtlabsinc`, `sourcegraph91`, `komodohealth`, `doordashusa`,
`togetherai`, `grafanalabs`, `lambda` (Lambda Labs on Ashby). When the API 404s,
**open the careers page and read the embed** (step 2) rather than guessing more.

---

## 2. If not found, detect the backend from the careers page

Fetch the careers page and grep for ATS signatures. Try a few URL shapes
(`careers.<name>.com`, `www.<name>.com/careers`, `jobs.<name>.com`).

```bash
UA="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/124.0 Safari/537.36"
html=$(curl -sL -m 15 -H "User-Agent: $UA" "https://careers.<name>.com")
echo "$html" | grep -oiE 'myworkdayjobs|myworkdaysite|eightfold|phenom|/widgets|icims|oraclecloud|boards.greenhouse|job-boards.greenhouse|jobs.lever.co|ashbyhq|smartrecruiters|jobvite|successfactors|taleo' | sort -u
```

- A **greenhouse/lever/ashby/smartrecruiters** signature → extract the exact slug
  from the URL and go back to step 1:
  ```bash
  echo "$html" | grep -oE '(boards|job-boards)\.greenhouse\.io/[a-zA-Z0-9_]+|jobs\.lever\.co/[a-zA-Z0-9_-]+|jobs\.ashbyhq\.com/[a-zA-Z0-9_-]+'
  ```
- **myworkdayjobs / myworkdaysite** → go to §3 (Workday).
- **eightfold** → §4. **phenom / /widgets** → §5.
- **icims / oraclecloud / jobvite / successfactors / taleo** → unsupported: set
  `ats: direct`, add `# <ATS> (unsupported)`, and the careers `url:`.
- No signature (JS SPA) and step 1 failed → mark `# UNVERIFIED - ATS not
  auto-identified`. (Open the page in a browser / check its XHR calls if you can.)

---

## 3. Workday

Endpoint (needs a browser User-Agent or it 403s):
```bash
curl -s -X POST "https://{tenant}.{dc}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs" \
  -H "User-Agent: $UA" -H "Content-Type: application/json" \
  -d '{"appliedFacets":{},"limit":1,"offset":0,"searchText":""}' | head -c 200
```
A good response has `{"total": N, "jobPostings":[...]}`.

Finding the three params:
- `tenant` + `dc`: grep the careers page for `<tenant>.<dc>.myworkdayjobs.com`.
- `site` is the **hard one** — it is the internal CxS id, which often differs
  from the URL alias and will **403 if wrong**. Try, in order:
  1. grep the page for `wday/cxs/<tenant>/<SITE>`;
  2. the path segment after the domain (e.g. `/panwexternalcareers`, `/External`,
     `/Careers`, `/<Tenant>careers`, `/<Tenant>ExternalCareerSite`);
  3. brute-test candidates against the endpoint until `total` is non-zero.

  Verified examples: NVIDIA `NVIDIAExternalCareerSite`, Micron `External`,
  CrowdStrike `crowdstrikecareers`, Palo Alto `panwexternalcareers`,
  Qualys `Careers`, Zendesk `zendesk`, Stem `StemInc`.

`*.myworkdaysite.com` variant (tenant is in the path, e.g. Snap
`wd1.myworkdaysite.com/recruiting/snapchat/snap`): set `host: myworkdaysite`,
`tenant: snapchat`, `dc: wd1`, `site: snap`.

Caveats: `limit` is capped at 20; dates are **relative** ("Posted Today"),
approximated by the scraper; `searchText` is a loose substring match, not a hard
filter. Verify end-to-end:
```bash
python3 -c "from scrapers import workday; print(len(workday.fetch({'name':'X','workday':{'tenant':'..','dc':'..','site':'..'}})))"
```

---

## 4. Eightfold

```bash
curl -s -H "User-Agent: $UA" \
  "https://{tenant}.eightfold.ai/api/apply/v2/jobs?domain={domain}&start=0&num=2&sort_by=relevance" | head -c 300
```
Good response has `{"count": N, "positions":[...]}`. Params: `tenant` = the
`*.eightfold.ai` subdomain (grep the page); `domain` = the `?domain=` value (grep
for `eightfold.ai/careers...domain=`). Verified: NetApp `netapp`/`netapp.com`,
Bayer `bayer`/`bayer.com`.

Caveats: `num` is hard-capped at **10** (paginate on `start`). Some tenants return
`count: null` / 0 from this endpoint even though the page uses Eightfold
(seen on Qualcomm, Micron) — if so, don't wire Eightfold; check for a Workday
backend instead, or mark UNVERIFIED.

---

## 5. Phenom

```bash
curl -s -X POST "https://{host}/widgets" -H "User-Agent: $UA" -H "Content-Type: application/json" \
  -d '{"ddoKey":"refineSearch","from":0,"size":2,"jobs":true,"counts":true,"keywords":"intern","all_fields":["category"],"global":true,"pageName":"search-results"}' | head -c 300
```
Good response has `{"refineSearch":{"totalHits":N,"data":{"jobs":[...]}}}`.
`host` is usually the careers host (`careers.<co>.com`) — but **the host that
serves `/widgets` is not always the page host**: Cisco (`jobs.cisco.com`) and
Splunk (`www.splunk.com`) show Phenom markers but their `/widgets` returns 0.
**Only wire it if the scraper returns jobs**; otherwise `ats: direct` +
`# Phenom (widgets 0 — UNVERIFIED)`. `keywords:"intern"` filters server-side here.
Verified hosts: `careers.mastercard.com`, `careers.hpe.com`, `careers.adobe.com`,
`careers.chewy.com`.

---

## 6. Decision tree (summary)

```
slug resolves on greenhouse/lever/ashby/gem/smartrecruiters  → wire it (verify identity + count)
careers page → workday / eightfold / phenom, params verify   → wire nested block
careers page → icims / oracle / jobvite / successfactors     → ats: direct  + "# <ATS> (unsupported)"
genuinely custom site, no standard ATS                       → ats: direct  + "# bespoke"
nothing resolves / SPA, can't tell                           → keep guess + "# UNVERIFIED - ATS not auto-identified"
```

---

## 7. After editing `companies.yaml`

1. Validate + smoke-test:
   ```bash
   python3 -c "import yaml; yaml.safe_load(open('companies.yaml')); print('YAML OK')"
   python3 -c "import main; from main import ATS_SCRAPERS as A; \
     c=[x for x in main.load_companies() if x['name']=='<NAME>'][0]; print(len(A[c['ats']](c)),'jobs')"
   ```
2. If you wired a previously not-found / direct company, remove it from the
   relevant table in `not-found.md` (and from its `# UNVERIFIED` flag).
3. For a brand-new ATS platform, you'd also add a `scrapers/<ats>.py` (copy an
   existing one — they're ~60–90 lines), register it in `main.py`
   (`ATS_SCRAPERS`, the import, and `source_labels`), then document it in
   `ats-additions.md`.

## 8. Common pitfalls recap
- Placeholder/squatted boards — always verify company name **and** job count.
- Workday `site` ≠ URL alias; wrong site → 403.
- Workday `*.myworkdaysite.com` needs `host: myworkdaysite`.
- Eightfold `num` cap = 10; some tenants return empty from the apply API.
- Phenom `/widgets` host must be verified to actually return jobs.
- SmartRecruiters case-insensitive; the others are case-sensitive.
- Intern detection (`filters.py`) is word-boundary based — titles like
  "International"/"Internal" are correctly **not** treated as intern roles.
