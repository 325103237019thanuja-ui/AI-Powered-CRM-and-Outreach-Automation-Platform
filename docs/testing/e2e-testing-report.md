# End-to-End Testing Report — AI-Powered CRM & Outreach Automation Platform

- **Repository:** v-ani-2006/AI-Powered-CRM-and-Outreach-Automation-Platform (main, commit e962ade)
- **Date:** 1 January 2027
- **Tester:** Bhaumik Bisht (UptoSkills intern)
- **Scope:** Full application explored like a real user — every page, navigation, buttons, forms, frontend↔backend communication, displayed results. No source code was modified; broken behaviour is documented only.
- **Screenshots:** `screenshots/` folder next to this report (53 screenshots).

## 1. Environment & Setup (per README)

| Step | Result |
|---|---|
| `cp .env.example .env` | Done. Note: `.env.example` starts with a UTF-8 BOM, so `source .env` in bash fails on line 1 (`$'\357\273\277#': command not found`). |
| Backend: `pip install -r backend/requirements.txt` (Python 3.12 venv) | ✅ Installed |
| `python database/run_migrations.py --dry-run` | ❌ `Error: DATABASE_URL environment variable is not set`. README gives no local PostgreSQL setup; `.env.example` only has a placeholder Neon URL. **No documented way to run the DB locally.** |
| `uvicorn backend.app.main:app --port 8000` | ✅ Starts; `/` and `/docs` 200 |
| Frontend: `npm install` (Node 24) | ✅ Installed |
| `npm run dev` (Vite, VITE_USE_MOCKS=true) | ✅ Runs at localhost:5173. Note README says mock is default, but `.env.example` sets `VITE_USE_MOCKS=false` — contradictory. |
| `npm run build` | ✅ Passes (1549 modules, ~377 kB JS). Production preview used for stable walkthrough; dev server also tested. |
| README clone URL | ⚠️ Points to `Akshay-Sharma777/...`, not the current team repo. |

Testing was done in three modes: (A) frontend mock mode, (B) frontend real mode (`VITE_USE_MOCKS=false`) against the running backend, (C) backend API directly via curl. Browser: headless Chromium (Playwright), console + network errors captured per page.

## 2. Coverage Summary

| Area | Tested how | Result |
|---|---|---|
| Login (valid, wrong password, empty, 4 demo roles, quick-demo buttons) | Form submit each case | ⚠️ Works, bugs B1/B8/B9 |
| Route protection (unauthenticated /pipeline, /admin, /my-leads, /system-health) | Direct URL without login | ✅ Redirect to /login (prod). ⚠️ Dev-mode bypass B7 |
| Lead Pipeline table (25/page, 48 leads) | Load, search "Acme" (6 rows), nonsense search (empty state ✅), sort, pagination p2 (26–48 ✅), row drawer, Kanban toggle | ⚠️ Claim broken B4 |
| My Leads | Search, empty state, Find HR Contact | ⚠️ Find HR no result B10 |
| Enrichment Queue | Select lead, cost estimate (2 credits), confirm modal, confirm → queue 8→7, processed list | ✅ Works in mock |
| Enrichment History | Load, pagination | ⚠️ Only 1 record, provider "Apollo" not offered elsewhere |
| HR Contacts | Search "Aarav" (4 rows), pagination | ✅ Works in mock |
| Campaign Manager (Draft Editor) | Nav click, Retry | ❌ Dead end B5 |
| Campaign Approval | 8 test scenarios, invalid scenario disables Approve ✅, approve flow | ⚠️ Ignores mock mode, ~10 s loading B7 |
| Campaign Outcomes | Load | ⚠️ All metrics "--", "provider data unavailable" |
| Suppression List | Load as admin | ❌ Placeholder only B6 |
| Hackathons | Load, location filter In-Person → 0 | ⚠️ 6 identical duplicated events, dates "Not specified" |
| System Health | Load, source filter buttons, auto-refresh | ⚠️ Claims DB "connected" while DB is down B2 |
| Error Center | Load, View detail (stack trace, AI root cause, replay/note UI) | ✅ Works in mock |
| Admin Users | Create User empty (validation ✅), valid create (user appears ✅), role/status columns | ✅ Works in mock |
| Admin Settings | API Keys tab, Update key modal, Scraper Army tab | ✅ UI works; masked sample keys displayed |
| UI Kitchen Sink | Load unauthenticated, modal open/Esc close | ⚠️ Public without login B7 |
| 404 page | Unknown URL | ✅ Shows 404 (with full nav + "Not Signed In") |
| Sign Out | Click, then revisit /pipeline | ✅ Redirects to login |
| Role-based nav | Login as researcher/campaigns/developer, check menus, visit /admin | ✅ Menus differ per role; /admin content not shown to non-admins |
| Backend API | curl: /, /docs, /openapi.json, /api/v1/health, login good/bad/empty, /auth/me, leads/users/campaigns/contacts/suppression/approvals/system/health/error_center with & without token | ⚠️ DB endpoints 500 B2/B3 |
| Frontend↔backend (real mode) | Login + pipeline against live backend | ❌ Silent mock fallback B3 |

## 3. Bugs Found

### B1 — HIGH: Fake login success when backend fails (hardcoded demo password in frontend)
- **Reproduce:** Run frontend in real mode (`VITE_USE_MOCKS=false`), stop the backend (or make login request fail), sign in with `admin@example.com` / `Password123!`.
- **Expected:** Login error — server unreachable.
- **Actual:** User is logged into the dashboard with a locally fabricated `demo-token-admin`. `frontend/src/pages/Login/index.jsx` catch block accepts any error and logs in if email is a demo user and password equals the hardcoded `Password123!`. Authentication can be bypassed in the UI whenever the API errors, and a real password is shipped in frontend code.
- **Evidence:** network log `FAILED POST http://localhost:8000/api/v1/auth/login` followed by dashboard load; screenshot `real-backend-pipeline.png`.

### B2 — HIGH: All database endpoints return 500 after ~10 s; health endpoint falsely reports "database: connected"
- **Reproduce:** Follow README setup (no DATABASE_URL available), login via API, `GET /api/v1/leads` with token. Same for `/users`, `/campaigns`, `/contacts`, `/suppression`.
- **Expected:** Either documented local DB setup, or fast, clear "database not configured" error; health should report DB down.
- **Actual:** Each request hangs ~10 s (psycopg pool timeout) then `500 INTERNAL_SERVER_ERROR`. Meanwhile `GET /api/v1/system/health` returns `"database":"connected"` and System Health UI shows Database "connected / Healthy" — hardcoded sample values, hiding the outage.
- **Evidence:** curl outputs; backend log `psycopg_pool.PoolTimeout: couldn't get a connection after 10.00 sec`; screenshot `system-health.png`.

### B3 — HIGH: 500 responses have no CORS headers → frontend silently shows sample data as if real
- **Reproduce:** Real mode frontend + running backend (DB down), login, open Lead Pipeline.
- **Expected:** Error banner "could not load leads".
- **Actual:** Page loads ~10–16 s, `GET /api/v1/leads` fails in browser (500 response lacks `Access-Control-Allow-Origin`, unlike 200/403 responses), then the table silently fills with 48 sample leads with **no mock/sample banner** on this page. A user cannot tell data is fake.
- **Evidence:** network `FAILED GET http://localhost:8000/api/v1/leads?...`; curl `-i` shows no CORS headers on 500; screenshot `real-backend-pipeline.png`.

### B4 — MEDIUM: "Claim" button on Lead Pipeline does nothing
- **Reproduce:** Mock mode, login admin, Lead Pipeline, click Claim on first lead, wait.
- **Expected:** Lead assigned to current user; row updates / button changes.
- **Actual:** Row still shows "Unassigned" and Claim button remains; no toast, no error. (26 Claim buttons present.)
- **Evidence:** screenshot `pipeline-claim-clean.png`.

### B5 — MEDIUM: Campaign Manager nav leads to dead end
- **Reproduce:** Login, click "Campaign Manager" in sidebar.
- **Expected:** Campaign list or draft editor with data.
- **Actual:** "Draft context is missing. Open this screen with draftId, or provide campaignId, opportunityId and recipientContactMethodId…" with a Retry button that loops to the same message. No way forward from UI.
- **Evidence:** screenshot `campaigns.png`.

### B6 — MEDIUM: Suppression List is a placeholder
- **Reproduce:** Login admin, open Suppression List.
- **Expected:** List of suppressed emails/domains, add/remove (backend `/api/v1/suppression` exists).
- **Actual:** Only heading + "Requires role: campaign_manager, admin" text — even though logged in as admin. No list, no form.
- **Evidence:** screenshot `suppression.png`.

### B7 — MEDIUM: Approval page ignores mock mode; dev-mode auth bypass; Kitchen Sink public
- **Reproduce:** Mock mode, open Campaign Approval; also (dev server, no login) open `/campaigns/approval` and `/campaigns/outcomes`; open `/kitchen` logged out.
- **Expected:** Mock data in mock mode; protected pages require login.
- **Actual:** Approval page calls real backend (`/api/v1/suppression`, `/api/v1/campaigns`) despite `VITE_USE_MOCKS=true`; Approve shows "Loading..." for ~10 s before locking via fallback. In dev mode approval/outcomes open **without login** (`currentUser || import.meta.env.DEV` in App.jsx). `/kitchen` component showcase is public in all modes.
- **Evidence:** console CORS errors on `campaigns-approval.png`; screenshots `unauth-campaigns-approval.png`, `kitchen.png`, `approval-result.png`.

### B8 — MEDIUM: Wrong-password login says "Session expired. Please log in again."
- **Reproduce:** Login with admin@example.com / wrong password.
- **Expected:** "Invalid email or password".
- **Actual:** Misleading session-expired banner. Empty submit shows no validation message at all.
- **Evidence:** screenshots `login-invalid.png`, `login-empty.png`.

### B9 — LOW: Quick Demo Login buttons only fill the form
- **Reproduce:** On login page click "Researcher".
- **Expected:** One-click demo login (as label suggests).
- **Actual:** Email/password filled, user must still click Sign In. Screenshot `quick-demo-researcher.png`.

### B10 — LOW: "Find HR Contact" (My Leads) shows no result
- **Reproduce:** My Leads → Find HR Contact on a lead.
- **Actual:** No contact, spinner, toast or error appears. Screenshot `my-leads-find-hr.png`.

### B11 — LOW: Sample-data quality issues
- Hackathons: 6 identical "National AI Builder Sprint" rows (organizer suffixed 2–6), schedule/deadline "Not specified", In-Person filter → 0. (`hackathons.png`, `hackathons-inperson.png`)
- Campaign Outcomes: every metric "--", "Metrics pending — provider data unavailable." (`campaigns-outcomes.png`)
- Enrichment History: single record, provider "Apollo" which is not a selectable provider in the queue. (`enrichment-history.png`)
- Admin Settings shows masked sample API keys (`sk-...4f2a` etc.) in mock mode. (`admin-settings.png`)
- Lead drawer fields (description, contacts, score breakdown) all "—". (`pipeline-lead-drawer.png`)

### B12 — LOW: Setup/documentation mismatches
- README clone URL is a different repo (`Akshay-Sharma777/...`).
- README: frontend "runs offline against mock data by default" vs `.env.example` `VITE_USE_MOCKS=false`.
- `.env.example` UTF-8 BOM breaks `source .env`.
- No local PostgreSQL setup documented, so backend DB features cannot be run by a new intern (root cause of B2).

## 4. Known / Previously Reported (not counted as new)
- AI-02 Gemini client issues (API key in URL, fake success without key, retry on 400/401) — already reported/fixed in a separate PR.
- FE-37-era Lead Pipeline mock filter bug (`status: 'all'` override showing no leads): **not reproduced** in this repo — default pipeline shows 48 leads correctly.

## 5. What Works Well
- Login for all 4 roles; role-based sidebar menus; non-admins cannot see Admin Users content.
- Pipeline search/filter/sort/pagination/Kanban/drawer; correct counts (48 leads, 25+23 pagination, search narrowing).
- Enrichment flow end-to-end in mock (select → cost → confirm → queue decreases, credits recorded).
- HR Contacts search + pagination; Error Center detail view; Admin create-user validation + creation; Settings tabs + update-key modal.
- Sign out + route protection (production build); 404 page; frontend production build passes.
- Backend: `/`, `/docs`, `/openapi.json`, `/api/v1/health`, login (200/401/422 correct), `/auth/me`, consistent error shape with correlation_id, 403 for unauthenticated API calls.

## 6. Conclusion
The UI is broad and mostly functional in mock mode, but the **real frontend↔backend path is not trustworthy yet**: no documented local DB, DB endpoints 500 after long timeouts, health reporting hides it, 500s break CORS, and both login and lead list silently fall back to fake data/success (B1–B3). Fixing the silent fallbacks and documenting/adding a local database setup should be the top priority before demoing against a real backend. Campaign Manager entry (B5), Suppression page (B6) and Claim button (B4) are the most visible broken user flows.
