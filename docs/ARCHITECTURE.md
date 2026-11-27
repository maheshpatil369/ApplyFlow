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
  routers/           one module per area (auth, overview, jobs, applications, contacts, resumes, studio,
                     followups, tracking, sources, settings, gmail_oauth)
  services/          domain logic (no HTTP): normalize, skills, experience, scoring, discovery, resumes,
                     templating_engine, email_utils, gmail, drafts, followups, classify, sync,
                     importer, exporter, backup, analytics, scheduler, common
  sources/           base.py (PoliteHttp, robots, registry) + adapters.py (Greenhouse, Lever, Ashby,
                     SmartRecruiters, Remotive, RSS, careers page JSON-LD, manual)
  templates/, static/   UI (compiled Tailwind CSS, vendored htmx, small CSP-safe app.js)
alembic/             migrations (0001 initial schema)
tests/               pytest suite with saved fixtures (no network)
```

## Data model

| Model | Purpose | Key constraints |
|---|---|---|
| `User` | the single owner; argon2 hash, optional encrypted TOTP, `session_version` for revocation | unique username |
| `UserProfile` | candidate profile, job preferences, sending settings (single row) | CHECK follow-up days 1–7, send cap 1–50 |
| `JobSource` / `SourceRun` | adapter config, health, rate limit, robots policy; per-run counts and filter reasons | unique (adapter, url) |
| `JobPosting` | normalised job, score + reasons, provenance, recruitment email + its source URL | **unique canonical_url**, indexed dedup_key/status/score |
| `Contact` | recruiter contact with provenance, verified/DNC/bounced/invalid flags | unique email |
| `ImportBatch` | CSV/XLSX/PDF import with mapping and results | — |
| `Resume` / `ResumeSkill` | stored PDF (UUID filename, SHA-256), extracted text; parsed skills/projects/experience | unique stored filename; unique (resume, category, value) |
| `Application` / `ApplicationEvent` | one application + full timeline | — |
| `EmailTemplate` | editable templates | unique name |
| `EmailDraft` / `EmailDraftRevision` | the exact email to approve; history of edits | **unique idempotency_key**; stable RFC 822 Message-ID |
| `EmailSendEvent` | every attempt: mode, result, Gmail IDs, attachment name/size/SHA-256, API status | — |
| `FollowUp` | follow-up per interval | **unique (application, interval)**, CHECK interval 1–7 |
| `InboundMessage` | classified reply/bounce/auto-reply/opt-out; manual correction flag | unique gmail_message_id |
| `GmailSyncState` | encrypted tokens, scopes, history cursor | single row |
| `AuditLog` | approvals, sends, logins, settings and data operations | indexed by time/action |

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
4. No scheduler job imports or calls the send path. A test enforces this.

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

## Design decisions

- **Server-rendered + HTMX**: no build step at runtime, works without JavaScript for core forms, and supports a strict CSP.
- **Deterministic everything**: scoring, matching and templating are plain rules with visible explanations and unit tests.
- **SQLite or PostgreSQL** through SQLAlchemy 2; JSON columns for small lists; Alembic migrations (`render_as_batch` for SQLite).
- **Single process**: APScheduler inside the app with `max_instances=1`; `--workers 1` in the deploy files; a standalone
  `cli scheduler` for multi-worker setups.
- **Gmail via REST (httpx)** rather than the Google client library: fewer dependencies, explicit error handling, and
  easy to mock with `httpx.MockTransport`.
