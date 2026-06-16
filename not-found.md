# Not-found / not-covered companies

The pipeline has scrapers for **greenhouse, lever, ashby, gem, smartrecruiters, workday, eightfold, phenom** (Tier 1), plus VC boards and SimplifyJobs. `companies.yaml` is the source of truth for each company's ATS; this doc tracks what the pipeline still returns **zero jobs for**.

- **Part A — UNVERIFIED (71):** guessed `ats`/slug doesn't resolve and the real ATS isn't confirmed. Flagged `# UNVERIFIED` in `companies.yaml`.
- **Part B — `direct`, no scraper (97):** `ats: direct` (custom/unsupported ATS). No `direct.py` scraper exists, so they're never attempted.

---

## Discovery pass — 2026-06-15

A multi-phase pass (slug-variant probing + careers-page ATS detection; see `discovery.md`) **resolved 18** previously not-found companies and **reclassified 8** to `direct` with their real (unsupported) ATS identified.

**Resolved & wired up:**

| Company | now | jobs |
|---|---|---|
| DoorDash | greenhouse `doordashusa` | 442 |
| Snap | workday `snapchat/wd1/snap` (myworkdaysite) | 40 |
| Freshworks | smartrecruiters | 78 |
| Sportradar | smartrecruiters | 50 |
| Tenable | greenhouse `tenableinc` | 54 |
| dbt Labs | greenhouse `dbtlabsinc` | 39 |
| Komodo Health | greenhouse `komodohealth` | 39 |
| Sourcegraph | greenhouse `sourcegraph91` | 8 |
| Belvedere Trading | lever `belvederetrading` | 12 |
| Lambda Labs | ashby `lambda` | 39 |
| Grammarly | greenhouse `grammarly` | board empty |
| Arctic Wolf | workday `arcticwolf/wd1/External` | 62 |
| Palo Alto Networks | workday `paloaltonetworks/wd5/panwexternalcareers` | 500 |
| Proofpoint | workday `proofpoint/wd5/proofpointcareers` | 40 |
| Qualys | workday `qualys/wd5/Careers` | 53 |
| Zendesk | workday `zendesk/wd1/zendesk` | 40 |
| Stem | workday `stem/wd12/StemInc` | 7 |
| Chewy | phenom `careers.chewy.com` | 8 |

**Reclassified to `direct` (ATS identified but unsupported):**

| Company | detected ATS | note |
|---|---|---|
| Arm, Rivian, Rippling, SiriusXM | iCIMS | unsupported ATS → `direct` |
| Lacework | Oracle Recruiting Cloud | unsupported → `direct` |
| Circle, eBay, Redfin | Phenom | `/widgets` returned 0; needs body tuning → `direct` UNVERIFIED |

---

# Part A — UNVERIFIED: ATS not yet confirmed (71)

These entries still carry a *guessed* `ats`/slug in `companies.yaml` that does not resolve, plus a `# UNVERIFIED` comment. The 2026-06-15 discovery pass (see `discovery.md`) detected a likely backend for some but could not fully wire or confirm them. Grouped by best current guess; the bulk are simply cases where the auto-guessed careers URL (`careers.<name>.com`) didn't resolve and need a human/agent to find the real careers page.

### Bespoke / own site (2)

| Company | current ats guess |
|---|---|
| Two Sigma | greenhouse |
| Uber | greenhouse |

### SuccessFactors/Taleo-likely (1)

| Company | current ats guess |
|---|---|
| Enphase Energy | greenhouse |

### Unidentified (careers page not auto-detected) (67)

| Company | current ats guess |
|---|---|
| Akuna Capital | greenhouse |
| Anduril | lever |
| Aurora | greenhouse |
| Booking Holdings | greenhouse |
| Box | greenhouse |
| Calix | greenhouse |
| Cerebras | greenhouse |
| Chainalysis | greenhouse |
| Checkout.com | greenhouse |
| Chegg | greenhouse |
| Chronosphere | greenhouse |
| CockroachDB | greenhouse |
| Color Health | greenhouse |
| Compass | greenhouse |
| Convoy | greenhouse |
| Couchbase | greenhouse |
| Cruise | greenhouse |
| DRW | greenhouse |
| Darktrace | greenhouse |
| Determined AI | greenhouse |
| DigitalOcean | greenhouse |
| DraftKings | greenhouse |
| Etsy | greenhouse |
| Firebolt | greenhouse |
| Flatiron Health | greenhouse |
| Fly.io | ashby |
| GOAT | greenhouse |
| Harness | greenhouse |
| HashiCorp | greenhouse |
| Hugging Face | greenhouse |
| Isovalent | greenhouse |
| Klarna | greenhouse |
| Lucid Motors | greenhouse |
| Marvell Technology | greenhouse |
| Maxar Technologies | greenhouse |
| Mimecast | greenhouse |
| Monday.com | greenhouse |
| Navan | greenhouse |
| Niantic | greenhouse |
| OctoAI | greenhouse |
| Opendoor | greenhouse |
| Particle | greenhouse |
| Planet Labs | greenhouse |
| Procore | greenhouse |
| Pulumi | lever |
| Rapid7 | greenhouse |
| Recorded Future | greenhouse |
| Recursion Pharmaceuticals | greenhouse |
| Replicate | ashby |
| Riot Games | greenhouse |
| Robust Intelligence | lever |
| SambaNova Systems | greenhouse |
| Schrodinger | greenhouse |
| SentinelOne | greenhouse |
| Silicon Labs | greenhouse |
| Snyk | greenhouse |
| Synadia (NATS) | ashby |
| Tempus | greenhouse |
| TimescaleDB | greenhouse |
| Turso | ashby |
| Unity Technologies | greenhouse |
| Vectra AI | greenhouse |
| Weights & Biases | greenhouse |
| Wiz | greenhouse |
| Zillow | greenhouse |
| Zoom | greenhouse |
| Zynga | greenhouse |

### Workday-likely (needs tenant/dc/site) (1)

| Company | current ats guess |
|---|---|
| A10 Networks | greenhouse |


---

# Part B — `direct`, no scraper (97)

Full list with careers URLs lives in `companies.yaml` (`ats: direct`). Two kinds of future work drive the priority:

- **Migrate (M)** — a *known* ATS behind a custom domain (Workday / Phenom / Eightfold / Oracle / iCIMS): needs only **discovery** (inspect careers page, add the nested config), no new code. The 2026-06-15 pass migrated NVIDIA→Workday, HPE→Phenom, NetApp→Eightfold this way. Newly-identified-but-unsupported: iCIMS (Arm, Rivian, Rippling, SiriusXM), Oracle (Lacework), Phenom (Circle, eBay, Redfin) — waiting on iCIMS/Oracle support or Phenom body-tuning.
- **Bespoke (B)** — a genuinely custom career site → needs a per-company Tier-3 scraper.

### Priority for future scrapers

| Priority | What | Groups |
|---|---|---|
| **P1** 🔴 | Bespoke, high SWE-intern value — build first | **HFT/Quant** (Jane Street, Citadel, Citadel Securities, HRT, Jump, DE Shaw, Five Rings, SIG, Virtu, Flow Traders, Cboe, CME); **Big Tech** bespoke (Google, Amazon, Meta, Microsoft, Apple); **SpaceX**, **Tesla** |
| **P2** 🟠 | High value but **migratable** — discovery, not new code | **Semiconductor** (Intel, AMD, Qualcomm, Broadcom, Cadence, Synopsys, TI, Microchip, Nordic, WD, Seagate); **GitHub, Atlassian, Shopify, ServiceNow, Salesforce, Oracle, IBM, LinkedIn**; **Gaming** (EA, Take-Two, Activision); **Illumina, Expedia, Dell**; iCIMS group once supported |
| **P3** ⚪ | Lower value / harder / niche | **Telecom**; **Networking/CDN**; **Cloud/Infra**; **Media** (Disney, WBD, NBCUniversal); **Defense** (Raytheon, Lockheed, Northrop, Booz Allen, Leidos, MITRE, SAIC); **National Labs**; **Consulting** (McKinsey, BCG, Accenture, Deloitte); Adyen, Itron, Dynatrace, TigerBeetle, Epic, Blue Origin, Mobileye |

> Tip: before any bespoke scraper, run the detect-and-extract recipe in `discovery.md` — several P-marked 'bespoke' guesses are actually migratable (e.g. Mobileye, Illumina are Workday).

### Full direct list (97)

| Company | careers URL |
|---|---|
| OVHcloud | https://careers.ovhcloud.com/ |
| Rackspace | https://jobs.rackspace.com/ |
| Equinix | https://careers.equinix.com/ |
| Akamai | https://careers.akamai.com/careers |
| Arista Networks | https://www.arista.com/en/careers |
| Juniper Networks | https://careers.juniper.net |
| F5 Networks | https://f5.com/company/careers |
| Fortinet | https://www.fortinet.com/corporate/careers |
| Ciena | https://careers.ciena.com/ |
| Viavi Solutions | https://www.viavisolutions.com/en-us/careers |
| Zayo | https://www.zayo.com/careers/ |
| Lumen Technologies | https://jobs.lumen.com/ |
| GTT Communications | https://www.gtt.net/us-en/careers |
| Cogent Communications | https://www.cogentco.com/en/about-cogent/careers |
| Intel | https://jobs.intel.com/en/search-jobs/Intern |
| AMD | https://careers.amd.com/careers-home/jobs?keywords=intern |
| Qualcomm | https://careers.qualcomm.com/careers/search?keywords=intern |
| Broadcom | https://careers.broadcom.com/ |
| Arm | https://careers.arm.com |
| Cadence Design Systems | https://cadence.com/en_US/home/company/careers.html |
| Synopsys | https://careers.synopsys.com/ |
| Texas Instruments | https://careers.ti.com/ |
| Microchip Technology | https://careers.microchip.com/ |
| Nordic Semiconductor | https://www.nordicsemi.com/About-us/Careers |
| Western Digital | https://jobs.westerndigital.com/ |
| Seagate | https://careers.seagate.com/ |
| Dynatrace | https://careers.dynatrace.com/ |
| Atlassian | https://www.atlassian.com/company/careers |
| GitHub | https://github.com/about/careers |
| TigerBeetle | https://tigerbeetle.com/careers |
| Lacework | https://careers.lacework.com |
| Jane Street | https://www.janestreet.com/join-jane-street/open-roles/ |
| Citadel | https://www.citadel.com/careers/open-opportunities/students/ |
| Citadel Securities | https://www.citadelsecurities.com/careers/open-opportunities/students/ |
| Hudson River Trading | https://www.hudsonrivertrading.com/careers/ |
| Jump Trading | https://www.jumptrading.com/careers/ |
| DE Shaw | https://www.deshaw.com/careers/internships |
| Five Rings | https://fiverings.com/apply/ |
| SIG (Susquehanna) | https://careers.sig.com/ |
| Virtu Financial | https://www.virtu.com/careers/ |
| Flow Traders | https://www.flowtraders.com/careers |
| Cboe Global Markets | https://careers.cboe.com/ |
| CME Group | https://jobs.cmegroup.com/ |
| Rippling | https://careers.rippling.com |
| Circle | https://careers.circle.com |
| Adyen | https://careers.adyen.com/ |
| Google | https://careers.google.com/jobs/results/?employment_type=INTERN |
| Amazon / AWS | https://www.amazon.jobs/en/search?base_query=intern&job_type=intern |
| Meta | https://www.metacareers.com/jobs?roles[0]=intern |
| Microsoft | https://jobs.careers.microsoft.com/global/en/search?q=intern |
| Apple | https://jobs.apple.com/en-us/search?team=internships |
| LinkedIn | https://careers.linkedin.com/ |
| Salesforce | https://careers.salesforce.com/ |
| Oracle | https://careers.oracle.com/ |
| IBM | https://www.ibm.com/employment/ |
| ServiceNow | https://careers.servicenow.com/ |
| Shopify | https://www.shopify.com/careers |
| Electronic Arts | https://jobs.ea.com/ |
| Take-Two Interactive | https://careers.take2games.com/ |
| Activision Blizzard | https://careers.activisionblizzard.com/ |
| SpaceX | https://www.spacex.com/careers/ |
| Blue Origin | https://www.blueorigin.com/careers |
| Raytheon | https://careers.rtx.com/ |
| Lockheed Martin | https://www.lockheedmartinjobs.com/ |
| Northrop Grumman | https://www.northropgrumman.com/careers/ |
| Booz Allen Hamilton | https://careers.boozallen.com/ |
| Leidos | https://careers.leidos.com/ |
| MITRE | https://careers.mitre.org/ |
| SAIC | https://jobs.saic.com/ |
| Tesla | https://www.tesla.com/careers/search |
| Rivian | https://careers.rivian.com |
| Mobileye | https://mobileye.com/careers/ |
| Dell Technologies | https://jobs.dell.com/ |
| Ericsson | https://jobs.ericsson.com/ |
| Nokia | https://careers.nokia.com/ |
| T-Mobile | https://careers.t-mobile.com/ |
| Verizon | https://mycareer.verizon.com/ |
| Comcast | https://jobs.comcast.com/ |
| AT&T | https://www.att.jobs/ |
| Epic Systems | https://careers.epic.com/ |
| Illumina | https://careers.illumina.com/ |
| eBay | https://careers.ebay.com |
| Expedia | https://careers.expedia.com/ |
| Disney / Hulu | https://jobs.disneycareers.com/ |
| Warner Bros Discovery | https://careers.wbd.com/ |
| NBCUniversal | https://www.nbcunicareers.com/ |
| SiriusXM | https://careers.siriusxm.com |
| Redfin | https://careers.redfin.com |
| Itron | https://careers.itron.com/ |
| Sandia National Laboratories | https://www.sandia.gov/careers/ |
| Lawrence Livermore | https://www.llnl.gov/join-our-team/careers |
| Argonne National Laboratory | https://www.anl.gov/hr/careers |
| Oak Ridge National Laboratory | https://jobs.ornl.gov/ |
| McKinsey (QuantumBlack) | https://www.mckinsey.com/careers |
| BCG X | https://careers.bcg.com/ |
| Accenture | https://www.accenture.com/us-en/careers |
| Deloitte | https://jobs2.deloitte.com/us/en |
