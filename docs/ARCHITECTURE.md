# Architecture

ApplyFlow is a single FastAPI process that serves server-rendered pages (Jinja2 + HTMX) and runs an in-process
APScheduler. The design favours simple, auditable building blocks over infrastructure: there's no Redis, no queue, no
microservices and no AI APIs.

```
app/
  main.py            app factory, security headers, sessions, error pages, lifespan (migrate + scheduler)
  config.py          env-based settings + production safety checks
  db.py, models.py   SQLAlchemy 2 engine/session + all models
  security.py        argon2, Fernet (MultiFernet rotation), CSRF tokens, rate limiter, safe filenames
  deps.py            auth dependency, CSRF dependency, flash messages, render helper
  templating.py      Jinja2 environment + display filters
  cli.py             init-db, create-user, generate-key, rotate-keys, discover, sync-gmail, backup, restore, …
  routers/           one module per area (auth, overview, jobs, companies, outreach, campaigns, applications,
                     contacts, resumes, studio, followups, tracking, sources, settings, gmail_oauth)
  services/          domain logic (no HTTP): normalize, skills, experience, scoring, discovery, resumes,
                     templating_engine, email_utils, gmail, drafts, followups, classify, sync,
                     importer, exporter, backup, analytics, scheduler, common,
                     safe_http (SSRF-safe fetcher), company_research, matching, outreach, campaigns,
                     tracking (evidence-based email status), charts (server-side SVG)
  sources/           base.py (PoliteHttp, robots, registry) + adapters.py (Greenhouse, Lever, Ashby,
                     SmartRecruiters, Remotive, RSS, careers page JSON-LD, manual)
  templates/, static/   UI (compiled Tailwind CSS, vendored htmx, small CSP-safe app.js)
alembic/             migrations (0001 initial schema, 0002 companies/outreach/campaigns — additive only)
tests/               pytest suite with saved fixtures (no network)
```

## Data model

| Model | Purpose | Key constraints |
|---|---|---|
| `User` | the single owner; argon2 hash, optional encrypted TOTP, `session_version` for revocation | unique username |
| `UserProfile` | candidate profile, job preferences, sending settings (single row) | CHECK follow-up days 1–7, send cap 1–50 |
| `JobSource` / `SourceRun` | adapter config, health, rate limit, robots policy; per-run counts and filter reasons | unique (adapter, url) |
| `JobPosting` | normalised job, score + reasons, provenance, recruitment email + its source URL | **unique canonical_url**, indexed dedup_key/status/score |
| `Contact` | recruiter / referrer / alumni contact: provenance, verified/DNC/bounced/invalid flags, LinkedIn URL, relationship status, last contacted | unique email (nullable: LinkedIn-only contacts) |
| `ContactJob` | contact ↔ job links (a person can be relevant to several jobs) | PK (contact, job) |
| `OutreachMessage` | Message Studio text (kind, style, subject, body, contact, job), “sent by me” time; `is_template` rows are saved templates | indexed kind, contact, job |
| `Interview` | interview round of an application: time, mode, status, notes, checklist (JSON) | indexed scheduled_at |
| `InterviewQuestion` | practice question + your answer, generated or manual | — |
| `ImportBatch` | CSV/XLSX/PDF import with mapping and results | — |
| `Resume` / `ResumeSkill` | stored PDF (UUID filename, SHA-256, plus a database copy `file_data` used when the disk copy is gone), extracted text; parsed skills/projects/experience | unique stored filename; unique (resume, category, value) |
| `Application` / `ApplicationEvent` | one application (stage, method, resume, contact, dates) + full timeline; stage changes are `stage` events (status history) | indexed stage |
| `EmailTemplate` | editable templates | unique name |
| `EmailDraft` / `EmailDraftRevision` | the exact email to approve; history of edits | **unique idempotency_key**; stable RFC 822 Message-ID |
| `EmailSendEvent` | every attempt: mode, result, Gmail IDs, attachment name/size/SHA-256, API status | — |
| `FollowUp` | follow-up per interval | **unique (application, interval)**, CHECK interval 1–7 |
| `InboundMessage` | classified reply/bounce/auto-reply/opt-out; manual correction flag | unique gmail_message_id |
| `GmailSyncState` | encrypted tokens, scopes, history cursor | single row |
| `AuditLog` | approvals, sends, logins, settings and data operations | indexed by time/action |
| `Company` | researched/contacted company: official-site fields + `research_sources` (field → URL), careers page, ATS, status | **unique domain**; indexed status, norm_name |
| `OutreachCampaign` | schedule (once / every 1–7 days, start, max attempts, max/day), approval (who, when, hash), automation flag, pause/stop reasons | CHECK interval 1–7, attempts 1–10, per-day 1–50 |
| `CampaignPosition` | one position in a campaign: linked opening, match breakdown, selected resume | unique (campaign, title) |
| `CampaignTarget` | one conversation thread = position × recipient, with its own schedule (`next_send_at`, `retry_after`) and stop reason | **unique (position, contact)** |
| `SchedulerLease` | DB lease so only one process runs a background job | PK name |

Additions to existing tables (all nullable or server-defaulted): `job_postings.company_id/department`, `contacts.company_id`,
`applications.company_id`, `email_drafts.campaign_target_id/sequence/approved_content_hash`,
`gmail_sync_state.auth_error/auth_error_at`, `user_profile.automation_opt_in/automation_emergency_stop`.
Migration `0005`: `applications.stage/application_method`, `contacts.linkedin_url/relationship_status/last_contacted_at`
and nullable `contacts.email`; stages and contact statuses are backfilled from existing data (applied/sent → Applied,
do-not-contact → Do Not Contact, emailed → Message Sent, replied → Replied).

## Key flows

### Discovery
`scheduler/job_discovery` or the *Run now* button → `discovery.run_source()` for each active source:
1. A lock prevents a second concurrent run of the same source (`running_since`, 30-minute stale timeout).
2. `adapter.fetch()` goes through `PoliteHttp`: per-host minimum interval (raised by `Crawl-delay`), timeout, 6 MB cap,
   a robots.txt check for crawl-type adapters (RFC 9309: 4xx = allowed, 5xx/unreachable = disallowed), and no retries.
   A 429 sets `next_run_at` using Retry-After (at least one hour).
3. Each `RawJob` → `JobFacts` (work mode, country, experience, skills) → `scoring.evaluate()` (hard filters, then the
   weighted score with reasons).
4. `upsert_job()`: existing canonical URL → update; otherwise filtered jobs are counted and dropped; otherwise an exact
   (normalised company, title, location) match → stored as `Duplicate` with `duplicate_of_id`; otherwise inserted.
   A recruitment email is stored only if it literally appears in the posting.
5. Complete-listing adapters (Greenhouse, Lever, Ashby) mark previously active jobs that vanished as `Expired`.
6. Errors are recorded per source. robots.txt disallow → auto-pause. Five consecutive failures → auto-pause.

### Draft → approval → send
1. `drafts.create_draft()` renders the template with `build_values()`. Skills are the intersection of the job's
   skills with the resume and profile skills. The resume comes from `recommend_resume()`, and
   `resume_choice_required` is set when confidence is low or two resumes are close.
2. The preview page shows every detail plus `check_draft()` blockers and warnings, and embeds
   `content_hash(draft)` = SHA-256 of (recipient, subject, body, resume, attach flag).
3. Approve → `send_draft(draft_id, approved_hash)`:
   - the hash must match the current content (an edit after preview forces re-review),
   - `check_draft` must have no blockers (suppression, provenance, lint errors, resume choice, cooldown, cap, follow-up
     rules, Gmail connected, required scope),
   - **atomic claim**: `UPDATE … SET status='sending', attempts=attempts+1 WHERE status IN ('draft','failed','unknown')`,
     so a double click or concurrent request cannot send twice,
   - on a retry, `reconcile_unknown()` searches Gmail Sent for `rfc822msgid:<Message-ID>` first,
   - builds `multipart/mixed(multipart/alternative(text/plain, text/html), application/pdf)` with the approved resume
     bytes (re-verified against the stored SHA-256),
   - mode `draft_only` → `drafts.create`; `test_self` → sends only to the connected address; `live` → `messages.send`,
   - success → `sent` + Gmail IDs + timeline; 4xx → `failed`; timeout/5xx → `unknown` (ambiguous). At most 3 attempts.
4. Only `campaigns.process_due` (scheduler) can call the send path without a click, and only with
   `automation=True`, which additionally requires Live mode, the global opt-in, no emergency stop, and the content hash
   the owner approved for that email (`approved_content_hash`). Discovery, reminders and sync never send.

### Follow-ups
`mark_due()` (hourly) only flags applications. The manager lists sent applications with `eligibility()`, which excludes
replies, bounces, DNC, invalid contacts, “no follow-up”/closed, already-sent intervals, pending follow-up drafts,
the per-application limit and not-yet-due items. Selected rows → `create_followup_drafts()` (unique per interval) →
each draft is approved individually. Follow-ups set `In-Reply-To`/`References` and the Gmail `threadId`.

### Sync
`sync()` uses the Gmail history API from the stored `historyId`. If the cursor has expired (404), or none exists, it
performs a full scan of tracked threads from the last 90 days plus mailer-daemon messages from the last 30 days, then
stores a fresh `historyId`. `classify()` is conservative: bounces need a mailer-daemon/DSN signal plus 5.x.x or
“address not found” text to count as *hard*; auto-replies are detected by `Auto-Submitted`/`X-Autoreply`/`Precedence`
or typical subjects; opt-out phrases mark the contact do-not-contact. Everything can be corrected manually.

### Company research
`company_research.research_company()` → `SafeHttp` (public IPs only, manual redirects re-validated, peer address
checked after connect, robots.txt, 2 MB cap) reads the homepage → careers page (linked, or `/careers`, `/jobs`) →
`detect_ats()` → official ATS adapter (`PoliteHttp`, fixed API hosts) or schema.org JobPosting JSON-LD →
`upsert_job(keep_filtered=True)` with `company_id`. Complete listings expire vanished jobs. The board can be followed by
daily discovery (a `JobSource`; `run_source` links its jobs back to the company).

### HR outreach → campaign → automation
1. `outreach.preflight()` validates/dedupes emails and positions, checks suppression, provenance and duplicate threads.
2. `build_campaign()` creates the company, contacts (`source_type=owner_provided`, provenance note), one
   `CampaignPosition` per title (opening link, `matching.match_job()`, resume recommendation) and one
   `CampaignTarget` + `Application` per position × recipient, with an initial draft and `max_attempts − 1` follow-up drafts
   (`drafts.create_draft()` with resume-derived values: project/internship lines verbatim, key skills, contact line).
3. `campaigns.approve()` checks the presented `approval_hash` (all pending drafts' content hashes + schedule), blockers
   (resume choice, missing file, lint, suppression, provenance) and stores each draft's `approved_content_hash`.
   Any later edit/regenerate clears it and pauses an active campaign.
4. `activate()` needs the global opt-in. Every `CAMPAIGN_TICK_MINUTES` (default 1; a server-side APScheduler thread, no browser involved), `job_campaigns` recovers interrupted sends
   (`sending` older than 15 min → `unknown`), runs a Gmail sync if something is due, then `process_due()` under the
   `campaigns` lease: per target it re-derives state from its drafts (`next_step`: first email at `start_at`, each
   follow-up `interval_days` after the previous accepted send, never before `retry_after`), applies stop conditions,
   respects the campaign/day and global caps and calls `send_draft(..., automation=True)`. Failures: 4xx → retry in
   1 h, stop after 3; ambiguous → retry in 30 min after a Sent-folder check; cap / 429 → tomorrow 09:00.
5. Sync hooks: reply → stop that thread (+ pause the recipient's other positions in the campaign if enabled);
   opt-out / hard bounce → stop every thread to that address; an expired refresh token → `auth_error` + pause campaigns.

### Email tracking
`tracking.email_status()` derives one status per draft from stored facts only. “Delivered” requires a reply or
auto-reply after the send; opens are never tracked.

## Design decisions

- **Server-rendered + HTMX**: no build step at runtime, works without JavaScript for core forms, and supports a strict CSP.
- **Deterministic everything**: scoring, matching and templating are plain rules with visible explanations and unit tests.
  No AI API is required; custom instructions are inserted verbatim rather than interpreted.
- **Derived schedule state**: a campaign thread's next step is recomputed from its drafts each tick, so a crash between
  "Gmail accepted" and "schedule updated" can neither skip nor repeat an email.
- **Theme tokens**: Tailwind colours are CSS variables; `html.dark` swaps the token set, so every page gets the same
  validated dark palette. `theme-init.js` (a blocking, CSP-safe file) applies the saved light/dark/system choice before paint.
- **SQLite or PostgreSQL** through SQLAlchemy 2; JSON columns for small lists; Alembic migrations (`render_as_batch` for SQLite).
- **Single process**: APScheduler inside the app with `max_instances=1`; `--workers 1` in the deploy files; a standalone
  `cli scheduler` for multi-worker setups.
- **Gmail via REST (httpx)** rather than the Google client library: fewer dependencies, explicit error handling, and
  easy to mock with `httpx.MockTransport`.

## Merging Job Alert into ApplyFlow (2026-12)

The project previously had two apps: **Job Alert** (`job_alert.py`, a stdlib-only CLI that checks ~95 company job
boards every 30 minutes and prints apply links + LinkedIn searches) and **ApplyFlow** (this web app). They were merged
into ApplyFlow rather than placed side by side:

| Job Alert feature | Where it lives now | Notes |
|---|---|---|
| Workday / Oracle / Amazon / Google fetchers | `app/sources/enterprise.py` adapters | Rewritten on `PoliteHttp`; robots.txt enforced (Job Alert didn't check it); Workday keeps the 4 s gap; Google limited to page 1 because its robots.txt disallows `page=` |
| Greenhouse / Lever / Ashby / SmartRecruiters fetchers | already in ApplyFlow (`adapters.py`) | ApplyFlow's versions read full descriptions; Job Alert's were not ported |
| `companies.json` directory, `find`, `add --url` | `app/sources/detect.py`, Sources → directory / “add from any job link” | the same file is read by both, so there is one list |
| Role / experience / location filters | ApplyFlow profile + scoring (`scoring.py`) | ApplyFlow's filter set was a superset |
| `people_links` (LinkedIn searches) | `app/services/referrals.py`, Referral Finder | extended from 3 to 5 categories; still links only |
| 30-minute background checks | ApplyFlow scheduler (daily discovery + manual “Run all now”) | per-source rate limits instead of a global loop |
| Desktop / ntfy / Telegram notifications, `alerts.html` | **not ported** | ApplyFlow uses in-app toasts and dashboard; `job_alert.py` still works for desktop pop-ups |

Decisions:

- **One contact table.** LinkedIn-only people are `Contact` rows with `email = NULL` (instead of a second “people”
  table). Every email path checks for an address (`create_draft` raises `DraftError`), so a LinkedIn contact can never
  be emailed by accident.
- **Message Studio stores text, never sends.** LinkedIn messages are copied and sent by the user; “I sent this” only
  records the fact and moves the contact's status forward (never backwards from Connected/Replied/Referral Received).
  Emails still go through Email Studio's approval flow.
- **Stages vs. email status.** `Application.stage` is the hiring pipeline; `email_status` stays the email lifecycle.
  Automatic updates (mark applied, application email sent) only move an application out of the pre-apply stages, so
  they never undo a stage set by hand.
- **Interview questions are rule-based** (`interview_prep.py`): skills → question bank, resume projects, HR/fresher
  banks, and company questions only from facts stored by Company Research. No AI key is needed.
- `job_alert.py` is kept unchanged as an optional, standalone desktop tool for students who don't run the web app.
