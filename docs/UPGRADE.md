# Upgrade to 1.1.0 — HR outreach, campaign automation, Gmail fixes (December 2026)

This upgrade is **additive**: one new Alembic migration (`0002`) adds tables and nullable / server-defaulted columns.
No existing row, resume, email, contact, job or application is changed or deleted, and nothing is sent automatically
until you explicitly enable automation, approve a campaign and activate it.

## 1. Issues found in the existing application (and fixed)

| Area | Problem | Fix |
|---|---|---|
| Gmail sync | A message deleted between "history list" and "fetch" (HTTP 404) aborted every incremental sync **forever** — the history cursor never advanced, so no further replies or bounces were detected | 404s are skipped and counted; other errors keep the cursor and are recorded |
| Gmail sync | Errors during a *full* resync escaped `sync()` unrecorded (no `last_sync_error`, partial work rolled back by the caller) | Full and incremental sync share one error path; work done is kept, the error is shown |
| Gmail sync | Reply/bounce times dropped the `+0530` offset of the `Date` header without converting (5.5 h wrong in IST) | Uses Gmail's `internalDate` (UTC), else converts the header to UTC |
| Gmail sync | "Draft only" mode: a Gmail draft you sent from Gmail was detected only if Gmail kept the same Message-ID; Gmail's web UI may assign a new one, so the email stayed "Draft" and follow-ups threaded to the wrong id | Matches by Message-ID, Gmail id, or the first message you sent in the thread; adopts the real Message-ID |
| Gmail sync | Replies that start a **new thread** (common for recruiters) were ignored | Messages from an address you emailed in the last 90 days are matched to your latest email to them (marked "new thread" so you can correct it) |
| Gmail OAuth | An expired/revoked refresh token (Google "Testing" apps expire after 7 days) raised an error but the app still showed "Connected"; sends just failed | `auth_error` is stored, the top bar and Settings show **Reconnect Gmail**, sends are blocked with a clear reason, campaigns pause |
| Gmail OAuth | Missing-scope errors were reported as a generic 403 | Clear "permission missing — reconnect" message |
| Sending | A process restart during a send left the draft in `sending` forever (no way to retry) | Stale `sending` (>15 min) becomes `unknown`; the next attempt checks Gmail Sent first |
| Sending | After an ambiguous attempt (timeout/5xx) **without** the read-only scope, the retry re-sent blindly → possible duplicate | Retry is refused unless Gmail Sent can be checked, or you confirm you checked it yourself |
| Sending | The resume file's existence was only discovered at send time (on Railway without a volume, files disappear on redeploy) | Checked up front as a blocker with instructions; also in campaign approval |
| Sending | Follow-up threading copied `In-Reply-To` at draft creation; `References` was a single id | Threading (thread id, In-Reply-To, References chain) is filled from what was actually sent, at send time |
| Sync | Two syncs could overlap (scheduler + "Sync now"/pre-send sync) | Database lease around scheduled syncs |
| Scheduler | Nothing guaranteed a single scheduler during Railway's rolling deploys (old + new container briefly overlap) | Database lease (`scheduler_leases`) + the existing atomic per-email claim |
| Resumes | A position known only by its title could never get a confident resume (max score 40 → always "choose manually") | Without job skills, role tags (65) and title similarity (35) decide — still explained |
| Templates | A sentence made only of a variable (e.g. `{education_sentence}`) merged with the next sentence, so one missing value dropped both | Sentence splitting understands variable-only sentences |
| Data deletion | "Delete contacts never emailed" would now hit campaign threads (FK) | Excludes contacts used by campaigns |
| Build | `make build` said it migrated a *scratch* DB but used `DATABASE_URL` from `.env` — on the server that is **production** | Uses a throwaway SQLite DB in `/tmp` |
| UI | The "i" helper (previous commit) attached an icon/tooltip to **every** input, button, link and heading, with generic text | Removed; contextual help only on the six advanced features you listed (+ approval) |
| UI | Dark mode was an override sheet with `!important` on some utilities: many components (hover states, borders, red/violet badges, focus rings, new pages) stayed light; a light flash on every page load | Token-based theme (CSS variables behind every Tailwind colour), System/Light/Dark toggle, applied before first paint |
| Lint | 5 ruff errors + 2 unformatted files from the deploy commit | Fixed (`ruff check`, `ruff format --check`, `mypy` all clean) |
| Repo | `Dockerfile.save`, `Dockerfile.save.1` are editor backup copies of the Dockerfile | Left in place — delete them yourself if you don't need them |

**Deployment risk to check:** on Railway, `APPLYFLOW_DATA_DIR=/data` must be a **mounted volume**. The Dockerfile no longer
declares `VOLUME` (Railway forbids it), so without a Railway volume the resume PDFs are wiped on each redeploy while
their database rows remain. ApplyFlow now detects this and blocks sending, but the files have to be re-uploaded.

## 2. Features added
HR Outreach (company + HR emails + positions → one personalised email per position, resume per position, provenance,
duplicate detection, contact history) · Company Research (official site, careers page, ATS detection, openings with
application URLs, match ranking, status, timeline) · transparent role matching · Campaign Automation (approval bound to
content, send now, test copies, schedules once/daily/every 2–7 days, start date/time, max attempts, max per day,
per-thread controls, emergency stop, automatic stopping) · Email Tracking (evidence-based statuses, filters, per-email
timeline) · Follow-ups (pending / scheduled / overdue / sent views, reschedule, pause, stop) · Dashboard with 8 cards and
charts from stored records · 12-section navigation · token-based light/dark/system theme · responsive mobile layouts.

## 3a. Follow-up fix: "The selected resume file is missing"
On Railway without a volume, every redeploy deleted the uploaded PDFs while their database rows stayed, so emails
could not be sent. Migration `0003` adds `resumes.file_data` (the PDF is now also kept in PostgreSQL) and
`user_profile.resume_check_mode`. At upgrade it copies every PDF still on disk into the database.
**PDFs that were already lost cannot be recovered**: open **Resumes**, each one marked *PDF missing* → **Replace PDF**
(the resume keeps its id, so campaigns and drafts stay linked). From then on, redeploys can't lose them.
**Settings → Resume check → Approve all** stops ApplyFlow from asking you to choose a resume when matching is unsure.

## 3c. Cache-proof static files
`app.js`, `app.css`, `htmx.min.js`, … are now referenced as `/static/js/app.js?v=<content hash>`. After a deploy every
browser fetches the new files on its next page load (no hard refresh needed); unchanged files stay cached for a year.
Pages themselves remain `no-store`. If you run a CDN in front of the app, no purge is needed either.

## 3b. Website version in Settings
Migration `0004` adds `app_releases`. On each start the app compares its build identity with the last release and,
if new, records the next number — shown at the bottom of **Settings** as **v0.1, v0.2, …** with the deploy time.
On Railway the identity is `RAILWAY_DEPLOYMENT_ID` (new for every deploy/redeploy; restarts keep it), and
`RAILWAY_GIT_COMMIT_SHA` / `RAILWAY_GIT_COMMIT_MESSAGE` provide the commit when you deploy from GitHub. Elsewhere it uses
`APPLYFLOW_BUILD_ID` (if you set it), the git commit, or a fingerprint of the code. Your first deploy after this
upgrade becomes **v0.1**.

## 3. Database migration `0002`
New tables: `companies`, `outreach_campaigns`, `campaign_positions`, `campaign_targets`, `scheduler_leases`.
New columns: `job_postings.company_id, department` · `contacts.company_id` · `applications.company_id` ·
`email_drafts.campaign_target_id, sequence (default 1), approved_content_hash (default '')` ·
`gmail_sync_state.auth_error (default ''), auth_error_at` · `user_profile.automation_opt_in, automation_emergency_stop (default false)`.
Foreign keys are named (`fk_*`) so `alembic downgrade 0001` works. Verified: upgrade on a copy of the local SQLite DB,
on fresh SQLite and on PostgreSQL 18 with representative rows (counts unchanged, schema identical to the models,
downgrade → upgrade round-trip).

## 4. New environment variables (optional)
| Variable | Default | Purpose |
|---|---|---|
| `GMAIL_SYNC_MINUTES` | `15` | Reply/bounce sync interval (was a fixed 30) |
| `CAMPAIGN_TICK_MINUTES` | `1` | How often the server checks for due campaign emails (a scheduled email goes out within about this long after its time) |

Everything else (Gmail OAuth client, keys, `DATABASE_URL`, `APPLYFLOW_DATA_DIR`, domain) stays exactly as it is.

## 5. Updating the hosted app on Railway — step by step
Run these from your machine in the project folder (Railway CLI: `npm i -g @railway/cli`, then `railway login` and
`railway link` to this project).

```bash
# 0) Make sure the app service has a volume mounted at /data (Railway dashboard → service → Volumes).
#    If it doesn't, add it BEFORE deploying, then re-upload your resumes after the deploy.

# 1) Back up PostgreSQL (use the Postgres service's *public* connection string from its Variables tab)
pg_dump "$DATABASE_PUBLIC_URL" --format=custom --file "applyflow-before-1.1-$(date +%F).dump"
pg_restore --list "applyflow-before-1.1-$(date +%F).dump" | head      # sanity check the dump is readable

# 2) Also download an app-level backup (includes resume PDFs, excludes login/Gmail tokens):
#    open https://<your-domain>/settings#data → "Download backup (.zip)"

# 3) Optional but recommended: rehearse the migration on a local copy of production
createdb applyflow_rehearsal && pg_restore --no-owner --dbname applyflow_rehearsal "applyflow-before-1.1-$(date +%F).dump"
DATABASE_URL=postgresql+psycopg://localhost/applyflow_rehearsal APPLYFLOW_DATA_DIR=$(mktemp -d) .venv/bin/python -m app.cli init-db

# 4) Check locally, then deploy (Railway builds the Dockerfile from the pushed branch)
make check                      # lint + types + 338 tests + build (no network, no production DB)
git push origin main            # or: railway up

# 5) Verify on the server (migrations ran on start because AUTO_MIGRATE=true)
railway logs                    # look for "Application startup complete" and no migration errors
railway ssh -- python -m alembic current        # expect: 0004 (head)
railway ssh -- python -m app.cli check-config   # expect: OK
curl -fsS https://<your-domain>/healthz         # {"status":"ok"}
```

After the deploy:
1. Open **Settings → Gmail**. If it says *Reconnect needed*, click **Reconnect Gmail** (your OAuth client and redirect URI
   are unchanged). Then **Email Tracking → Full resync** once, so the new new-thread reply detection runs over the
   last 90 days.
2. Open **Resumes** and confirm each resume downloads (no "missing from storage" warning).
3. Campaign automation stays **off** until you enable it in **Settings → Campaign automation**.

**Rollback:** redeploy commit `448c8a8` (the last pre-upgrade version; `4caf4dc` already contains part of this upgrade) after running
`railway ssh -- python -m alembic downgrade 0001` (drops only the new tables/columns), or restore the `pg_dump` file with
`pg_restore --clean --no-owner --dbname "$DATABASE_PUBLIC_URL" <dump>`.

Keep **one** replica and one uvicorn worker (the Dockerfile already uses `--workers 1`). The scheduler lease makes a
brief overlap during a deploy safe, but don't scale the service horizontally.

## 6. Test results (this upgrade)
* `pytest`: **338 passed** (172 existing + 166 new, incl. 6 for resume storage / resume check mode, 10 for the version feature, 18 for the Live toggle and typing suggestions, 15 for the clock and future-only scheduling, 26 for Quick Send, 3 for cache-proof static files, 6 for the audit log search; outreach & campaigns 30, company research/SSRF/matching 31, Gmail
  fixes 11, web flows 10). No network: Gmail, websites and ATS APIs are mocked; no real email is sent.
* `ruff check .` clean · `ruff format --check .` clean · `mypy app` clean · `make build` OK.
* Migration `0002`: SQLite (copy of your local DB + fresh) and PostgreSQL 18 — data preserved, schema = models, downgrade OK.
* Campaign flow on PostgreSQL 18 end-to-end (multi-position × multi-recipient campaign, approve, activate, scheduler
  tick, no duplicates on the next tick, lease exclusion, stop on reply, tracking, dashboard, backup → restore, contact wipe).
* Pages rendered in headless Chromium at desktop and 390 px width in light and dark themes.

**Gmail integration tests** (mocked Gmail REST): token refresh on 401, `invalid_grant` → reconnect state + blocked
sends + paused campaigns, 429/5xx classification, MIME with correct per-position PDF attachment (SHA-256 checked),
threading headers for follow-ups, Message-ID reconciliation after ambiguous sends, deleted-message skip, cursor
handling, UTC timestamps, Gmail-draft-sent detection with a new Message-ID, new-thread replies, bounce/opt-out effects.

**Scheduler / automation tests:** due initials sent once with the right attachments; follow-up exactly after the
interval and threaded; max attempts completes the thread and campaign; per-campaign and global daily caps defer to the
next day; waits in Draft-only/Test mode; emergency stop; approval invalidated by edits (campaign pauses, nothing sent);
reply stops only that conversation (+ pauses the same recipient's other positions, other campaigns untouched); hard
bounce / opt-out / do-not-contact stop all threads to that address; Gmail auth expiry pauses campaigns; 4xx retried then
stopped after 3; ambiguous result reconciled without a duplicate; stale `sending` recovered; one scheduler via lease.

## 7. Known limitations
* **Not tested against live Gmail or live company websites** from this environment (no credentials/network use in tests).
  Do a Test-mode send and one Draft-only send after deploying.
* Company research reads the homepage and one careers page only (no crawling, no JavaScript). Sites that render jobs
  with JavaScript only, or use an ATS other than Greenhouse/Lever/Ashby/SmartRecruiters, show "check the careers page
  yourself" — openings are never guessed. Industry and company size appear only if the site publishes them as
  structured data.
* "Delivered" can only be shown when the recipient's side answers (reply/auto-reply); Gmail offers no delivery receipts.
  Opens are intentionally not tracked.
* Replies that arrive in a new thread are matched to your most recent email to that address; with several positions to
  the same recruiter, check the match (correct it in Email Tracking → Replies & bounces).
* Custom instructions are inserted as written; there is no AI rewriting (by design: no paid APIs, no invented content).
* Gmail's own sending limits apply regardless of ApplyFlow's caps; keep daily caps modest.
