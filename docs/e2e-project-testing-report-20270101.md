# End-to-end project testing report

**Test date:** 1 January 2027 (IST; server timestamps are UTC)  
**Repository:** 325103237019thanuja-ui/AI-Powered-CRM-and-Outreach-Automation-Platform  
**Tested baseline:** upstream `main`, `e962ade20cdbe9340ce81c89fc935c8538ba3af7`  
**Scope:** Full-stack application QA, including README setup, authenticated role navigation, browser interactions, API responses, database state and existing tests. Report only; no fixes.

## 1. Executive summary

**Result: Partially functional; not ready for real-data end-to-end acceptance.** The app ran locally after documented temporary database setup workarounds. Login, lead detail/claim, contact listing, campaign CRUD, draft generation/save, suppression API CRUD and several frontend controls worked. However, the standard migration and seed process failed; real lead listings returned HTTP 500, the enrichment endpoint rejected a valid database UUID, the HR Valid filter returned 422, and administrative/error-management integrations were incomplete. In particular, a successful-looking frontend screen is not evidence of successful backend communication: Lead Pipeline silently displayed 48 fixture leads while the database held four.

- 4 authenticated roles tested in real API mode and explicit offline mock mode.
- 68 authenticated page visits, 15 unique application routes, plus login and sign-out attempts.
- Frontend: 194/194 existing tests passed; ESLint and production build passed.
- Python suite: 851 passed, 1 failed, 1 skipped on final run.
- Initial direct API campaign: 40 checks (30 expected outcomes, 7 unexpected HTTP results, 3 connection resets). Supplemental fresh-connection requests resolved the three resets and checked missing write routes, contact filters and suppression.
- No provider lookups, external emails, real credentials, actual scraper runs or live production mutations. Only disposable local data was used.
- All 323 tracked files of the tested commit were verified against their Git blob SHA-1 values at the end: **0 modified/missing**. Dependencies, local environment, test harness, logs and screenshots remained outside the proposed change. PR changes consist of this Markdown report only.

This tests the current upstream baseline, not unmerged fork feature branches (including FE-16's later commit). Findings on this baseline must not be interpreted as claims that a later feature branch still contains the same problem.

## 2. Repository and test environment

The README quickstart and backend/frontend development guides were followed. The baseline contains:

| Area | Location and architecture |
|---|---|
| Frontend | `frontend/`: React/Vite SPA with React Router, npm, shared UI components, role-based sidebar, `src/api/client.js` and feature service modules |
| Backend | `backend/app/`: FastAPI, Pydantic DTOs, psycopg/PostgreSQL, JWT authentication, API routers under `app/api/v1/`, services and repositories |
| Database | `database/migrations/`, `database/seeds/`, `database/run_migrations.py` |
| Contracts | `contracts/openapi.yaml` |
| Other subsystems | `automation/`, `ai/`, scraper/workflow and deployment documentation |

Runtime: Linux disposable QA workspace; Python 3.12.16, Node 24.24, npm 11.21, Vite 5.4.21, FastAPI 0.119.1, psycopg 3.2.13, PostgreSQL 16.16; headless Chromium 158 through Playwright. Local services: backend 8000, real frontend 5173 (`VITE_USE_MOCKS=false`), explicit mock frontend 5174 (`VITE_USE_MOCKS=true`, unreachable loopback backend by design). Provider sandbox/mock configuration and empty external-provider keys; browser external requests blocked. Separate disposable databases for browser/API QA and Python tests.

### Setup execution and outcomes

From repository root, after verifying the upstream SHA, the following README steps were attempted:

```sh
cp .env.example .env
python -m venv /tmp/crm-qa-venv
# Activate the virtual environment.
pip install -r backend/requirements.txt
python database/run_migrations.py --dry-run
# Supply a local disposable DATABASE_URL in the process environment.
python database/run_migrations.py --dry-run
python database/run_migrations.py
uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
cd frontend
npm install
npm run dev
```

The initial clone in this execution environment failed TLS certificate verification (self-signed certificate in chain); no TLS bypass was used. An available Git archive was extracted at the exact verified upstream SHA and checked against all tracked Git blob hashes; existing environment files and installed dependencies from the archive were not reused. PostgreSQL startup initially failed with `FATAL: could not create any Unix-domain sockets` in the sandbox; a TCP-only local server was used. The installed Chromium wrapper pointed at a missing binary, so a standalone headless Chromium runtime was used. These three are **environment limitations**, not repository defects.

README's dry run initially failed (QA-01). With exported DATABASE_URL, it discovered 10 migration files. Applying the migrations through the runner failed (QA-02). Executing the original migrations individually in autocommit against a disposable DB succeeded. Executing original demo seed SQL then failed (QA-03). For QA only, the six invalid UUID literals in the seed statement text were replaced in memory with valid hexadecimal prefixes (m → e, s → f), not written back to the repository. Both isolated databases were populated with 4 users, 4 opportunities, and demo relationships. The backend and both frontends then started and responded. This workaround does not validate the standard setup process and is not a proposed fix.

## 3. Browser coverage

The browser logged in using seeded accounts for admin, researcher, campaign manager and developer, clicked role-visible sidebar links in both modes, and opened additional defined routes directly. Screens were inventoried and representative controls were actually exercised. Direct API checks complemented UI interactions; an element being visible or click being accepted is not considered verification of persisted results.

| Route / workflow | Actual browser interaction and result |
|---|---|
| `/login` | 4 roles × 2 modes logged in. Real POST login returned 200; wrong credentials returned 401 and did not navigate. Mock login also worked offline. |
| `/pipeline` | Table/Kanban toggle passed (aria-pressed updated). Search, score/status/assignment/source filters, experience inputs and clear were exercised; real filters triggered failed lead requests, empty search 200. Sort/pagination browser automation was inconclusive (locator timeout); real Claim verified independently by API + DB. External Apply links not followed. |
| `/hackathons` | Location/date filters exercised; real list call 200 with empty DB subset. Mock results render. External Apply not followed. |
| `/my-leads` | Refresh, sample toggle, filters/search, Find HR Contact clicked when present; real lead/budget fetches returned 200 for empty/available subsets. Actual assigned lead list after claim returned 500. No live provider call. |
| `/enrichment` | Mock: individual and all-selection, deselection, disabled button at zero, provider change/cost, cancel and reopen verified; confirmed mock lookup reduced queue from 8 to 7. Real: populated fallback queue is inaccurate and API UUID execution fails. No real enrichment success asserted. |
| `/enrichment/history` | One visible hardcoded result and disabled Previous/Next on one page in both modes; not a genuine audit history (QA-14). |
| `/hr-contacts` | Search, no-result state, clear, page-size and available pagination exercised; real initial list/search 200, Valid filter 422. Risky/deliverable tested by API. Mock filter control works. |
| `/campaigns` | Standard sidebar landing and Retry do not open a usable campaign list (QA-12). |
| `/campaigns?campaignId=…&opportunityId=…&recipientContactMethodId=…` | With valid seeded context, draft loaded, subject/body edited, Save clicked. Real POST draft 200 and PATCH draft 200; mock editor also exercised. No sending. |
| `/campaigns/approval` | Direct route visited; 7 invalid scenarios blocked, valid scenario enabled, blank subject blocked. No final dispatch clicked (external sending out of scope). Real campaign/suppression GET 200. |
| `/campaigns/outcomes` | Direct route visited; page renders placeholders “Metrics pending — provider data unavailable,” no live events/metrics to verify. |
| `/suppression` | Sidebar opens placeholder, no list/search/add/delete controls (QA-13). Backend GET, POST and DELETE verified separately with disposable entry. |
| `/system-health` | Refresh, auto-refresh toggle, and four source category filters exercised. Health GET 200 but values are static; failed lead queue requests seen. No n8n service started (QA-15). |
| `/error-center` | Refresh, category/status filter, View, note field exercised. Mock note save/replay attempted; note saved. Real note Save returns 404 and shows explicit failure (QA-11). Real replay not triggered because it can initiate a job. |
| `/admin` | Create User blank/invalid email validation, valid disposable name/email creation, activation/deactivation tested in both browser modes; real-mode UI explicitly switched to sample data because backend failed. Actual user creation/updates not persisted via backend (QA-09). |
| `/admin/settings` | Direct route, API Keys and Scraper Army tabs, fake key input/save, available source switches and explicit mock source test exercised. Real admin endpoints returned 404, mock/sample actions only (QA-10). No real key submitted. |
| `/kitchen` | Showcase buttons, form controls, modal confirm/cancel exercised. Sign-out on this route leaves app shell visible (QA-16). |
| Sign-out | Admin sign-out from protected settings redirected to login; sign-out on kitchen failed to redirect for researcher/campaign manager/developer in both modes. |

Role navigation (each mode): admin 15 routes including direct links; researcher 7 sidebar routes; campaign manager 6; developer 6. The 15 unique authenticated routes are listed above (draft editor with query context is the same /campaigns route). No uncaught JavaScript page errors in the navigation sweep. Multiple network failures were captured; no claim that the absence of a page crash means the workflow passed.

## 4. Findings

Severity: **High** = core real-data workflow/setup blocked or materially misleading; **Medium** = limited workflow/data/UX defect; **Low** = documentation/setup friction. A gap may be an intentionally unfinished feature; this report does not equate it with a regression. Error logs below are captured evidence excerpts; IDs are disposable seed values. No tokens or secret values included.

### QA-01 — README migration step cannot find DATABASE_URL (Low, documentation/setup)

**Location:** [README.md:59–71](../README.md#L59-L71); [database/run_migrations.py:109–121](../database/run_migrations.py#L109-L121).

**Reproduce:** Copy `.env.example` to `.env` as directed, without exporting DATABASE_URL. Execute `python database/run_migrations.py --dry-run`.

**Expected:** Runner reads the configured local database or instructions require exporting it. **Actual:** Runner reads only CLI argument/process environment. Copying the file alone is insufficient.

```text
Error: DATABASE_URL environment variable is not set and --db-url not provided.
```

**Workaround verified:** Export a disposable database URL or pass `--db-url`; dry run lists 10 pending migrations. No source changes.

### QA-02 — Migration runner fails on first migration (High, setup blocker)

**Location:** [database/run_migrations.py:79–89](../database/run_migrations.py#L79-L89); [database/migrations/001_users_roles.sql:4](../database/migrations/001_users_roles.sql#L4), [line 41](../database/migrations/001_users_roles.sql#L41).

**Reproduce:** On a fresh PostgreSQL 16 database with DATABASE_URL configured, run `python database/run_migrations.py`.

**Expected:** All migrations recorded and applied. **Actual:** First migration fails; outer psycopg transaction/savepoint conflicts with SQL file's explicit BEGIN/COMMIT.

```text
Found 10 migration files.
Applying pending migrations:
  Applying 001_users_roles.sql...
ERROR running migrations: savepoint "_pg3_1" does not exist
```

All original migrations could be run individually in autocommit for testing; the standard runner remained broken.

### QA-03 — Demo seed contains invalid UUID values (High, setup blocker)

**Location:** [database/seeds/001_demo.sql:67–72](../database/seeds/001_demo.sql#L67-L72), [lines 132–135](../database/seeds/001_demo.sql#L132-L135); [database/migrations/003_opportunities_contacts.sql](../database/migrations/003_opportunities_contacts.sql).

**Reproduce:** On migrated PostgreSQL, execute the original `database/seeds/001_demo.sql`.

**Expected:** Demo accounts/leads/contact methods/suppression rows populate. **Actual:** PostgreSQL rejects the non-hexadecimal UUID prefixes in the contact methods insert. The later suppression IDs similarly use s, which is invalid hexadecimal.

```text
psycopg.errors.InvalidTextRepresentation: invalid input syntax for type uuid: "m0000001-0000-0000-0000-000000000001"
```

Temporary in-memory substitution allowed local QA, not a repository change.

### QA-04 — Nonempty lead list crashes with HTTP 500 (High, confirmed BE defect)

**Location:** [backend/app/api/v1/leads.py:33–56](../backend/app/api/v1/leads.py#L33-L56), [172–184](../backend/app/api/v1/leads.py#L172-L184); [backend/app/repositories/leads_repo.py:164–180](../backend/app/repositories/leads_repo.py#L164-L180).

**Reproduce:** With seeded rows, authenticate; open Lead Pipeline or send GET `/api/v1/leads`. Then GET `/api/v1/leads?status=needs_enrichment`.

**Expected:** 200 paginated records matching database. **Actual:** 500 in both calls; empty search 200, detail GET for the same lead 200. Repository returns native UUID/datetime objects; list DTO requires string id/discovered_at and passes raw rows to response constructor.

```text
GET /api/v1/leads -> 500 INTERNAL_SERVER_ERROR
GET /api/v1/leads?status=needs_enrichment -> 500 INTERNAL_SERVER_ERROR
pydantic_core._pydantic_core.ValidationError: 8 validation errors for PaginatedLeadsResponse
items.0.id
  Input should be a valid string [type=string_type, input_type=UUID]
items.0.discovered_at
  Input should be a valid string [type=string_type, input_type=datetime]
```

**Impact:** Pipeline, assigned lead listing and enrichment queue cannot reliably consume persisted leads. Empty DB testing would miss this.

### QA-05 — Real-mode pipeline/queue silently switch to fake data (High, confirmed FE integration defect)

**Location:** [frontend/src/api/leads.js:149–181](../frontend/src/api/leads.js#L149-L181); [frontend/src/api/enrichment.js:149–165](../frontend/src/api/enrichment.js#L149-L165), [183–204](../frontend/src/api/enrichment.js#L183-L204).

**Reproduce:** Run frontend with `VITE_USE_MOCKS=false`, connect to the local seeded API, login and navigate Pipeline and Enrichment Queue.

**Expected:** Backend rows or an honest failure state. **Actual:** Backend response 500 lacked CORS header; browser reports CORS/network error despite successful preflight. Lead API catches NETWORK_ERROR and substitutes fixtures; queue uses that same service. Real-mode screens present fixture rows without disclosing this substitution.

```text
Browser: REQUEST_FAILED GET /api/v1/leads?... net::ERR_FAILED
Pipeline: Showing 1–25 of 48 leads
Enrichment Queue: Showing 6 of 6 leads waiting for enrichment
Database: SELECT count(*) FROM opportunities                        -> 4
Database: SELECT count(*) FROM opportunities WHERE status='needs_enrichment' -> 1
```

Explicit mock mode separately showed 8 dedicated queue rows. The real-mode fake data is different from the explicit mock-mode list. Network-error fallback also exists on enrichment execution and credit retrieval; fabricating real-mode success would be dangerous. No such real enrichment success was observed or claimed.

### QA-06 — Enrichment endpoint rejects valid UUID lead IDs (High, confirmed BE defect)

**Location:** [backend/app/api/v1/enrichment.py:17–44](../backend/app/api/v1/enrichment.py#L17-L44); [database/migrations/003_opportunities_contacts.sql](../database/migrations/003_opportunities_contacts.sql).

**Reproduce:** As researcher/admin, GET `/api/v1/leads/b0000003-0000-0000-0000-000000000003` (200), then POST `/api/v1/leads/b0000003-0000-0000-0000-000000000003/enrich` with:

```json
{"provider":"contactout","confirmed_credits":1}
```

**Expected:** Valid UUID reaches enrichment service and either returns outcome or legitimate service/credit error. **Actual:** HTTP 422, before the service can run, because `lead_id = int(id)` rejects a UUID string.

```text
GET /api/v1/leads/b0000003-0000-0000-0000-000000000003 -> 200
POST /api/v1/leads/b0000003-0000-0000-0000-000000000003/enrich -> 422
{"status":422,"code":"VALIDATION_ERROR","message":"Request validation failed. Please check the supplied data."}
```

This issue was previously identified in FE-16 context; it is independently reproduced on current upstream. No provider request sent; DB enrichment_requests count remained zero.

### QA-07 — ContactOut credit estimate inconsistent with backend sandbox estimate (Medium, confirmed contract discrepancy)

**Location:** [frontend/src/api/enrichment.js:36–50](../frontend/src/api/enrichment.js#L36-L50); [backend/app/services/enrichment_service.py:11–22](../backend/app/services/enrichment_service.py#L11-L22), [184–190](../backend/app/services/enrichment_service.py#L184-L190).

**Reproduce:** Open queue and inspect a ContactOut row; switch provider to Snov.io. Compare with sandbox provider estimates in service code.

**Expected:** Frontend confirmation cost matches authoritative backend estimate. **Actual:** UI displayed ContactOut 2 credits, Snov.io 1, while backend sandbox estimates 1 per lookup for both. Backend rejects confirmed credits different from estimate.

```text
Observed queue row (ContactOut): 2 credits
Observed queue row (Snov.io): 1 credit
CREDITS_PER_LOOKUP = { contactout: 2, snov: 1 }
Backend provider sandbox estimated_credits: 1 (both)
```

Full credit deduction could not be exercised because QA-06 prevents valid UUID execution. This is a baseline discrepancy, not a claim about actual third-party pricing.

### QA-08 — HR Contacts “Valid” filter sends unsupported enumeration (Medium, confirmed FE/BE mismatch)

**Location:** [frontend/src/pages/HRContacts/index.jsx:12–16](../frontend/src/pages/HRContacts/index.jsx#L12-L16), [frontend/src/api/contacts.js:128–140](../frontend/src/api/contacts.js#L128-L140); [backend/app/api/v1/contacts.py:47–62](../backend/app/api/v1/contacts.py#L47-L62).

**Reproduce:** Real mode → HR Contacts → verification status dropdown → Valid. Clear filter to restore list.

**Expected:** Filter returns deliverable contacts. **Actual:** UI sends `verification_status=valid`; backend accepts deliverable, undeliverable, catch_all, risky, unknown, failed, not valid.

```text
GET /api/v1/contacts?page=1&page_size=10 -> 200
GET /api/v1/contacts?page=1&page_size=10&verification_status=valid -> 422
GET /api/v1/contacts?verification_status=deliverable -> 200
GET /api/v1/contacts?verification_status=risky -> 200
```

Mock mode supports the UI's value, which masks the real integration problem.

### QA-09 — Admin users cannot retrieve or persist real user records (High, confirmed API failures/integration gap)

**Location:** [backend/app/api/v1/users.py:18–58](../backend/app/api/v1/users.py#L18-L58); [frontend/src/api/users.js:5–11](../frontend/src/api/users.js#L5-L11); [frontend/src/pages/Admin/Users.jsx:150–180](../frontend/src/pages/Admin/Users.jsx#L150-L180).

**Reproduce:** Login as administrator, click Admin Settings (/admin). Try user list/search; attempt create or role/active update using actual backend routes.

**Expected:** Real users load and authorized changes persist. **Actual:** GET raises PostgreSQL indeterminate parameter type in `%s IS NULL` condition; POST/PATCH routes are not implemented. Browser shows sample-data banner and local mock user creation/activation works, not persistence.

```text
GET /api/v1/users -> 500
GET /api/v1/users?search=Rita -> 500
psycopg.errors.IndeterminateDatatype: could not determine data type of parameter $1
POST /api/v1/users -> 405
PATCH /api/v1/users/22222222-2222-2222-2222-222222222222 -> 404
GET /api/v1/users [researcher] -> 403 (expected)
```

Database contained four original users. Mock user changes did not create backend rows. No authorization bypass found for the tested endpoint.

### QA-10 — Admin settings are backed by sample data rather than real endpoints (Medium, confirmed integration gap)

**Location:** [frontend/src/api/adminSettings.js:5–9](../frontend/src/api/adminSettings.js#L5-L9), [115–172](../frontend/src/api/adminSettings.js#L115-L172); [backend/app/main.py:197–214](../backend/app/main.py#L197-L214).

**Reproduce:** Login admin; directly open /admin/settings and switch API Keys/Scraper Army tabs. In sample mode use a fake value and source toggle.

**Expected:** Real admin settings read/update via authorized API when implemented. **Actual:** GET keys and sources return 404; UI explicitly says sample data is being shown. Fake local key/source changes exercised, no actual credentials submitted. API module identifies pending backend contracts.

```text
GET /api/v1/admin/settings/keys -> 404 RESOURCE_NOT_FOUND
GET /api/v1/admin/sources -> 404 RESOURCE_NOT_FOUND
UI: Showing sample data because mock mode is on or the backend could not be reached.
```

A missing integration, not evidence that the local mock controls are broken.

### QA-11 — Error Center “Save note” cannot persist (Medium, confirmed integration gap)

**Location:** [frontend/src/pages/ErrorCenter/index.jsx:15–21](../frontend/src/pages/ErrorCenter/index.jsx#L15-L21), [309–319](../frontend/src/pages/ErrorCenter/index.jsx#L309-L319); [backend/app/api/v1/error_center.py:63–70](../backend/app/api/v1/error_center.py#L63-L70).

**Reproduce:** Login admin or developer in real mode, Error Center → View an error → enter QA note → Save note.

**Expected:** Note saved via PATCH and survives reload. **Actual:** GET works, PATCH returns 404 and UI correctly reports failure. Mark-resolved shares the absent PATCH route; not separately submitted in real mode.

```text
GET /api/v1/error_center -> 200
PATCH /api/v1/error_center/err_001 -> 404
UI: The server could not save this change (PATCH /error_center/{id} may not be available yet). Your changes were not saved.
```

Mock note save produced “Note saved”; no real replay job was started. Existing comments acknowledge contract change pending.

### QA-12 — Campaign Manager navigation lands on a draft missing context (High, confirmed navigation defect)

**Location:** [frontend/src/components/layout/Sidebar.jsx:17](../frontend/src/components/layout/Sidebar.jsx#L17); [frontend/src/App.jsx:226–234](../frontend/src/App.jsx#L226-L234); [frontend/src/pages/CampaignManager/DraftEditorPage.jsx:40–55](../frontend/src/pages/CampaignManager/DraftEditorPage.jsx#L40-L55), [87–107](../frontend/src/pages/CampaignManager/DraftEditorPage.jsx#L87-L107).

**Reproduce:** Login campaign manager/admin; click Campaign Manager via sidebar, then Retry or the back-to-Campaign-Manager link.

**Expected:** Campaign listing/workflow provides context to select a draft. **Actual:** /campaigns renders DraftEditorPage without required route context; Retry cannot supply IDs and back link points back to /campaigns. Reproduced both modes.

```text
URL: /campaigns
AI Draft Review & Editor
Draft context is missing. Open this screen with draftId, or provide campaignId, opportunityId and recipientContactMethodId from the campaign workflow.
[Retry] [← Campaign Manager]
```

Backend campaign CRUD succeeded; providing valid query IDs allowed real draft generation/save. Failure is in the default navigation/workflow.

### QA-13 — Suppression List is only a placeholder (Medium, confirmed unfinished frontend scope)

**Location:** [frontend/src/App.jsx:236–248](../frontend/src/App.jsx#L236-L248); [backend/app/api/v1/suppression.py:52–100](../backend/app/api/v1/suppression.py#L52-L100).

**Reproduce:** Login campaign manager/admin → Suppression List.

**Expected:** View actual opt-outs, search and perform authorized add/remove. **Actual:** placeholder title and description; no list, search or mutation controls. Both modes.

```text
Suppression & Do-Not-Contact List (FE-26)
Manage unsubscribed emails and opt-out domains to preserve sender reputation.
Requires role: campaign_manager, admin
Browser controls within page: none
GET /api/v1/suppression -> 200
POST /api/v1/suppression -> 201
DELETE /api/v1/suppression/{disposable-created-id} -> 200, removed=true
```

Disposable local entry was removed. Backend capability exists, but UI is unfinished; not a claim of backend failure.

### QA-14 — Enrichment History displays fabricated static record in real mode (Medium, confirmed data-integrity defect)

**Location:** [frontend/src/pages/EnrichmentQueue/History.jsx:9–33](../frontend/src/pages/EnrichmentQueue/History.jsx#L9-L33).

**Reproduce:** With no enrichment requests in database, login admin/researcher in real mode → Enrichment History.

**Expected:** Actual previous lookup records or empty state. **Actual:** hardcoded Apollo/LinkedIn success displayed, no network calls from page.

```text
UI: requester 1 | 10/30/2026, 10:30:00 AM | Apollo | Success | 2 | LinkedIn
UI: Showing 1 record(s)
Backend requests from History page: none
SELECT count(*) FROM enrichment_requests -> 0
```

Pagination operates on static array, not a genuine audit trail.

### QA-15 — System health reports hardcoded service status and consumed credits (Medium, confirmed data-integrity defect)

**Location:** [backend/app/api/v1/health.py:24–40](../backend/app/api/v1/health.py#L24-L40).

**Reproduce:** Start only local FastAPI/PostgreSQL/frontend (no n8n), open System Health or GET `/api/v1/system/health`.

**Expected:** Health values distinguish live checks from unknown/unavailable and actual budget usage. **Actual:** endpoint returns static statuses/counts; n8n online despite absent local service, credit usage nonzero with no enrichment records. Configured budget values are settings-driven, not the usage fields.

```text
GET /api/v1/system/health -> 200
{"status":"healthy","n8n_status":"online","database":"connected",
 "daily_credits_used":14,"daily_credit_budget":50,
 "monthly_credits_used":240,"monthly_credit_budget":1000,
 "errors_24h":0,"active_sources":7,"quarantined_sources":0}
```

UI refresh controls work, but response is not proof of real service health or consumed credits.

### QA-16 — Sign-out on UI Kitchen Sink leaves app shell/default admin navigation (Medium, confirmed UX/auth-state defect)

**Location:** [frontend/src/App.jsx:106–117](../frontend/src/App.jsx#L106-L117), [140–144](../frontend/src/App.jsx#L140-L144), [172](../frontend/src/App.jsx#L172); [frontend/src/components/layout/Sidebar.jsx:9–25](../frontend/src/components/layout/Sidebar.jsx#L9-L25).

**Reproduce:** Login as researcher/campaign manager/developer, navigate UI Kitchen Sink, click Sign Out.

**Expected:** Explicit sign-out returns user to login or public screen without privileged navigation. **Actual:** logout removes stored auth state, but Kitchen is unguarded and shell remains; missing user defaults sidebar role to admin. Both mock and real modes. No protected-data access demonstrated.

```text
FAIL real logout on kitchen: sign out left user on /kitchen with application shell
FAIL mock logout on kitchen: sign out left user on /kitchen with application shell
Timeout 5000ms exceeded. waiting for navigation to "**/login"
```

The Kitchen page is a UI showcase; this finding is about inconsistent logout/navigation state, not proof of unauthorized backend data access.

## 5. Direct API verification

All HTTP checks against local FastAPI and PostgreSQL; request authorization supplied when necessary. Representative results:

| Endpoint | Actual | Result |
|---|---|---|
| POST /api/v1/auth/login | 200 (4 roles), 401 invalid | Pass |
| GET /api/v1/auth/me | 200 (4 roles) | Pass |
| GET /api/v1/leads (unauthenticated) | 403 | Pass |
| OPTIONS /api/v1/leads | 200 | Pass |
| GET /api/v1/leads (nonempty) | 500 | Fail QA-04 |
| GET /api/v1/leads?status=needs_enrichment | 500 (fresh connection) | Fail QA-04 |
| GET /api/v1/leads?search=qa-does-not-exist | 200, items=[], total=0 | Pass |
| GET /api/v1/leads?page=0 | 422 | Pass |
| GET /api/v1/leads/{existing UUID} | 200 | Pass |
| POST /api/v1/leads/{UUID}/claim | 200, assigned_to persisted in DB | Pass |
| GET /api/v1/leads/{UUID}/status | 200 needs_enrichment | Pass |
| POST /api/v1/leads/{UUID}/enrich | 422 | Fail QA-06 |
| GET /api/v1/contacts | 200 | Pass |
| GET /api/v1/contacts?page=0 | 422 | Pass |
| GET /api/v1/contacts?verification_status=valid | 422 | Fail QA-08 |
| GET /api/v1/contacts?verification_status=deliverable or risky | 200 each | Pass |
| GET /api/v1/users (admin) | 500 with/without search | Fail QA-09 |
| GET /api/v1/users (researcher) | 403 fresh connection | Pass |
| POST /api/v1/users; PATCH /api/v1/users/{UUID} | 405; 404 | Missing QA-09 |
| GET /api/v1/admin/settings/keys; /admin/sources | 404 each | Missing QA-10 |
| GET /api/v1/health; /system/health | 200 each | Response available; metric validity fails QA-15 |
| GET /api/v1/error_center | 200 | Pass for response; persistence separate |
| PATCH /api/v1/error_center/err_001 | 404 | Fail QA-11 |
| GET /api/v1/campaigns; GET /campaigns/{id} | 200 | Pass |
| POST /api/v1/campaigns | 201 | Pass |
| PATCH /api/v1/campaigns/{id}; DELETE /campaigns/{id} | 200; 204 | Pass |
| POST /api/v1/campaigns (blank name) | 422 | Pass |
| GET /api/v1/campaigns (researcher) | 403 | Pass |
| GET /api/v1/suppression | 200 | Pass |
| POST /api/v1/suppression; DELETE /suppression/{id} | 201; 200 removed=true | Pass |
| POST /api/v1/campaigns/{id}/drafts | 200, server-template | Pass sandbox |
| PATCH /api/v1/drafts/{id} | 200 | Pass browser request |

URLs in table abbreviated after /api/v1 where unambiguous. Initial API run had three connection-reset errors after server 500s; queue GET, researcher users GET and users POST were repeated with fresh HTTP clients to obtain their definitive status. Tests of response codes do not establish all edge cases or full API security.

## 6. Existing automated tests (actually executed)

Commands and captured terminal summaries:

**Frontend — in frontend/:**

```sh
npm test
npm run lint
npm run build
```

```text
Test Files  18 passed (18)
     Tests  194 passed (194)
Duration 5.58s
```

ESLint completed with exit 0 and no warnings/errors under `--max-warnings 0`.

```text
✓ 1549 modules transformed.
dist/index.html                   0.74 kB
dist/assets/index-CBrmXkwz.css     3.16 kB
dist/assets/index-B--7hTeo.js    378.33 kB
✓ built in 1.90s
```

**Python — repository root, isolated database:**

```sh
python -m pytest -q
```

First run: 847 passed, 5 failed, 1 skipped. Four scraper webhook tests expect the test secret rather than the copied environment-placeholder secret. With the test-specific `SCRAPER_INGEST_SECRET` exported only for the test process, re-run:

```text
FAILED automation/tests/test_runner.py::test_never_exceeds_configured_concurrency_limit
E   EOFError
1 failed, 851 passed, 1 skipped, 8 warnings in 22.97s
```

The failure is a multiprocessing EOFError; the log does not prove the concurrency limit itself is violated. It needs independent reproduction in normal developer/CI environment. Python suite was **not** fully green. No tests added or changed; original passing tests are not proof of live integration. Separate external AI provider, scraper, n8n and email-dispatch suites were not run against real services.

## 7. Limitations and follow-up

- Broad route and control coverage, not exhaustive combinatorial testing or a guarantee every repeated row action was verified. Some browser automation attempts had locator timeouts (pipeline sorting/page-size; initial user/HR form locators). Corrected HR/user form tests succeeded, but pipeline sorting was not conclusively verified. The mock lead filter assertion also returned an uninformative failure; it is not reported as an application defect without stronger evidence.
- No real external provider use, real email dispatch, external Apply navigation, server-side scraper execution, live n8n workflow, paid credits or production credentials. These require authorized integration testing in a configured nonproduction environment.
- Real enrichment success, downstream queue transition/persistence and live credit deduction blocked by QA-04/QA-06; mock success cannot close those acceptance criteria. Outcomes unavailable; no live delivery event exists.
- No full penetration test, load test, cross-browser/responsive audit or exhaustive role/route access matrix. Tested authenticated sidebar role visibility, login failures and representative API authorization.
- The standard migration/seed setup still needs attention; all QA workaround data lived in disposable local databases. No actual application fixes included.

### Priority recommendations for maintainers (report only)

1. Reproduce clean database migration and seed blockers (QA-01–03).
2. Restore real lead retrieval and remove misleading fallback behavior (QA-04–05).
3. Resolve UUID enrichment contract and credit consistency (QA-06–07), then retest persisted queue state and credit ledger.
4. Resolve contact filter, admin and Error Center API mismatches (QA-08–11).
5. Complete campaign/suppression navigation and truthful history/health, verify sign-out (QA-12–16).
6. Repeat E2E in a configured integration sandbox after maintainers address the issues; investigate Python multiprocessing failure independently.

**Final status:** Testing report only. No source code modified, no issues fixed, no real external operations sent, and no claim that the application is fully functional.
