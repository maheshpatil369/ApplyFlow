# ApplyFlow

ApplyFlow is a private, single-user web app for job discovery and application tracking, built for freshers and early-career software developers. It:

- **discovers** relevant openings from compliant sources (official job-board APIs, publisher feeds, schema.org data on career pages), with a goal of about 30–40 leads a day,
- **scores** each lead with transparent, deterministic rules and shows why it scored that way,
- helps you **apply manually** on the employer's official site and keeps a full timeline,
- drafts a **tailored application email** from templates (no AI) with the right resume attached,
- **sends only after you approve that exact email**, one at a time, through the Gmail API (OAuth 2.0),
- tracks replies and bounces, and manages **follow-ups** at intervals of 1–7 days that you approve individually,
- runs **HR outreach**: enter a company, HR email(s) and one or more positions → it researches the company's official
  website and careers page, ranks the published openings against your profile, picks the right resume per position and
  writes a separate personalised email for each,
- optionally runs **automated campaigns** (opt-in, Live mode only): after you approve the exact emails and activate a
  campaign, follow-ups go out on your schedule (every 2 days by default) and stop by themselves on a reply, bounce or opt-out.

> **What ApplyFlow will not do:** scrape LinkedIn/Indeed/Naukri/Glassdoor, bypass logins, CAPTCHAs or robots.txt, invent jobs or recruiter emails, guess addresses, send in bulk, send anything you have not approved in its exact form, send automatically unless you opted in and activated that campaign, auto-submit applications, or promise inbox placement, opens or replies.

| Overview | Job Discovery | Draft review & approval |
|---|---|---|
| ![Overview](docs/screenshots/overview.png) | ![Job Discovery](docs/screenshots/job-discovery.png) | ![Draft](docs/screenshots/draft-preview.png) |

| Job detail | Follow-up Manager | Mobile |
|---|---|---|
| ![Job detail](docs/screenshots/job-detail.png) | ![Follow-ups](docs/screenshots/follow-up-manager.png) | ![Mobile](docs/screenshots/mobile-overview.png) |

*These screenshots come from the running app in demo mode (`APPLYFLOW_DEMO_MODE=true`). Every record in them is labelled “(demo)” and uses `example.com` addresses.*

---

## Contents
1. [Features](#features)
2. [Architecture](#architecture)
3. [Prerequisites](#prerequisites)
4. [Quick start on Kali Linux](#quick-start-on-kali-linux)
5. [Setup on Windows / macOS / other Linux](#setup-on-windows--macos--other-linux)
6. [Environment variables](#environment-variables)
7. [Database & owner account](#database--owner-account)
8. [Gmail OAuth setup (Google Cloud Console)](#gmail-oauth-setup-google-cloud-console)
9. [Running locally](#running-locally)
10. [Job sources & scheduled discovery](#job-sources--scheduled-discovery)
11. [Test mode & a safe first send](#test-mode--a-safe-first-send)
12. [Production deployment](#production-deployment)
13. [Hosting options & free-tier limits](#hosting-options--free-tier-limits)
14. [Backup, restore & updates](#backup-restore--updates)
15. [Troubleshooting](#troubleshooting)
16. [Security checklist before going public](#security-checklist-before-going-public)
17. [Development: tests, lint, build](#development-tests-lint-build)
18. [What needs your own credentials](#what-needs-your-own-credentials)

More docs: [UPGRADE (Dec 2026)](docs/UPGRADE.md) · [ARCHITECTURE](docs/ARCHITECTURE.md) · [SECURITY](docs/SECURITY.md) · [SOURCES](docs/SOURCES.md) · [USER GUIDE](docs/USER_GUIDE.md) · [CHANGELOG](CHANGELOG.md)

---

## Features

| Area | What you get |
|---|---|
| **Profile & preferences** | Onboarding wizard covering target roles, experience levels, maximum years required, cities, country, remote/hybrid/onsite, an opt-in for international remote roles, skills, include/exclude keywords, and a daily lead target. Nothing about you is pre-filled. |
| **Discovery** | Adapters for Greenhouse, Lever, Ashby, SmartRecruiters, Remotive, RSS/Atom, careers pages (schema.org JSON-LD) and — ported from Job Alert — Workday, Oracle Recruiting, amazon.jobs and Google Careers, plus manual URL entry and CSV/XLSX import. A built-in directory of ~145 companies (shared with `job_alert.py`) and “add from any job link” detection make adding a company one click. Each source has its own rate limit, timeout, robots.txt handling, health status, run history, and pause/resume. It runs daily on a schedule and on demand. |
| **Quality** | URL canonicalisation, conservative dedup (canonical URL first, then exact normalised company + title + location), and exclusion of senior, non-technical, over-experienced, wrong-location, expired and region-locked remote roles. Each filter reason is counted per run. Missing data shows as “Not listed”. |
| **Scoring** | Role 30 + experience 20 + skills 25 + location/work mode 15 + recency 10 + keyword bonus, with a per-factor explanation for every job. |
| **Applications** | Save / Not relevant / Open official application / Mark applied / Create email draft. Ten stages (Interested → Selected / Rejected / Withdrawn) with table, Kanban board and calendar views; application method, resume used and recruiter contact per application; every stage change is recorded in the timeline. |
| **Referral Finder** | Per company or job: LinkedIn people-search links for your college alumni, people in the same role, team leads, recruiters and HR — opened in a new tab in your own signed-in browser. ApplyFlow never fetches LinkedIn. Save the people you pick (name, designation, LinkedIn URL, related jobs, private notes) and track their status (Not Contacted → Referral Received / Do Not Contact). |
| **Message Studio** | Connection notes (300-character counter), referral requests, cold LinkedIn messages, HR emails, follow-ups and alumni messages in five styles, built only from your profile, best-matching resume, the job and the contact; missing facts are left out and listed. Edit, copy, regenerate, clear, word/character counters, history, templates, “I sent this” (updates the contact). Nothing is sent automatically. |
| **Interview Prep** | Interview rounds with date/time, mode, notes and an 8-item checklist; practice questions generated offline from the job's skills, your resume projects, HR and fresher banks and saved company research; write and save your answers. |
| **Resumes** | Upload multiple PDFs. Text is extracted locally with PyMuPDF and parsed into skills, projects and experience keywords. Role tags, private storage and SHA-256 integrity checks are included. Matching is deterministic (skills 60, role tags 25, title similarity 15). You must choose explicitly when confidence is low or two resumes score close together. |
| **Email Studio** | Editable templates (fresher, internship, referral, follow-up) with variables. A sentence whose data is missing is dropped rather than invented, and raw braces never appear. Includes spam/length lint, plain-text plus clean HTML, and draft revision history. |
| **Sending** | Gmail API with OAuth 2.0 (PKCE plus a single-use, time-limited state). Three modes: **draft only** (default), **test** (to your own address) and **live**. Approval is tied to a hash of the exact previewed content. Includes an atomic claim against double sends, Message-ID reconciliation before any retry, a daily cap, a re-contact cooldown, and do-not-contact/bounce/invalid suppression. |
| **Follow-ups** | Intervals of 1–7 days (enforced by the database), filters (sent X days ago, date range, company, title, recipient, resume, statuses), batch draft creation with individual approval, threaded replies, uniqueness per interval and a per-application limit. |
| **Tracking** | Gmail history-cursor sync with full-resync fallback. Classifies replies, auto-replies, hard and soft bounces, and opt-outs, with manual correction. Detects Gmail drafts you later sent yourself. Open tracking is not used. |
| **Data** | CSV/XLSX/PDF import with column mapping and preview. CSV/XLSX export protected against formula injection. Backup ZIP (data plus resumes, credentials excluded) and restore. Deletion controls and an audit log. |
| **Security** | Argon2 passwords, optional TOTP, CSRF on every write, rate limits on login and OAuth, strict CSP with no inline scripts, secure cookies, HSTS in production, Fernet-encrypted tokens with key rotation, and a refusal to start in production with insecure config. |
| **Company Research** | Enter a domain: reads the official homepage (title, description, schema.org Organization, products in the site navigation, technologies mentioned), finds the careers page and detects Greenhouse / Lever / Ashby / SmartRecruiters boards (Workable, Recruitee, Zoho, Keka, Darwinbox, Freshteam are detected and linked). Openings come from official public APIs or schema.org JobPosting data. Every value records the URL it came from; missing values say so. SSRF-safe fetching (public IPs only, every redirect re-validated), robots.txt enforced. |
| **Role matching** | Transparent per-opening match: skills 40 %, experience 20 %, project relevance 15 %, location/work mode 15 %, role 10 %; components without data are left out, not guessed. Best / second-best positions are highlighted with the reasons. |
| **HR Outreach** | Company + one or more HR emails + one or more positions (or tick discovered openings). Validates and de-duplicates addresses, records where each address came from, refuses suppressed contacts, warns about duplicate outreach and shows previous communication. One personalised email per position (subject, skills, a project line and internship line taken verbatim from the resume selected for that position, your contact details) plus follow-up drafts. |
| **Quick Send** | A small pop-up (top bar, Dashboard, HR Outreach) that needs only an email and a position: the contact is recorded as provided by you, the best-matching resume is attached, and the email goes out according to the sending mode (Live → sent, Draft → Gmail draft, Test → copy to yourself). Duplicates, do-not-contact/bounced addresses and the re-contact cooldown are enforced; if something needs attention the email is kept as a draft with the reason. Company, contact name and notes can be added later. |
| **Campaign Automation** | Review page with every email + attachment, per-position resume override, regenerate, test copies to yourself, approve (bound to a SHA-256 of each email), “send first emails now”, or activate the schedule (one-time, daily, every 2–7 days; start date/time; max emails per thread; max per day). Pause/resume/cancel per campaign or per thread, postpone a thread, global emergency stop. A database lease guarantees one scheduler at a time. |
| **Email Tracking** | One evidence-based status per email (drafted, scheduled, sending, Gmail draft, sent, delivered — only with a reply/auto-reply as evidence —, replied, hard/soft bounced, failed, unknown, follow-up due, cancelled), filters by company, HR email, position, status, date, resume and campaign, and a full timeline per email. |
| **UI** | FastAPI + Jinja2 + HTMX, Tailwind compiled locally (no runtime CDN), responsive with a mobile drawer navigation, keyboard focus styles, and honest empty, loading, error and confirmation states. |

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    UI[Jinja2 pages + HTMX]
  end
  subgraph ApplyFlow["ApplyFlow (FastAPI, single process)"]
    R[Routers<br/>auth · jobs · studio · followups · settings …]
    S[Services<br/>scoring · matching · templating · drafts · sync]
    A[Source adapters<br/>Greenhouse · Lever · Ashby · SmartRecruiters · Remotive · RSS · JSON-LD<br/>Workday · Oracle · Amazon · Google]
    SCH[APScheduler<br/>discovery · reminders · sync · campaigns<br/><i>sends only approved + activated campaigns</i>]
  end
  DB[(SQLite / PostgreSQL<br/>SQLAlchemy + Alembic)]
  FS[(Private data dir<br/>resumes · imports · backups)]
  G[Gmail API<br/>OAuth 2.0]
  J[Public job APIs / feeds<br/>robots.txt respected]

  UI <--> R --> S
  S --> DB
  S --> FS
  SCH --> A --> J
  SCH --> S
  S -- "send only after approval" --> G
  S -- "read replies/bounces" --> G
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the data model, request flow and design decisions.

## Prerequisites

- **Python 3.11 or newer** (the verified build used Python 3.13).
- `git` and `unzip` (or use the ZIP directly).
- Optional: **Node.js 18+**, only if you want to rebuild the CSS. A compiled `app/static/css/app.css` is already included.
- Optional: **PostgreSQL 14+** for hosted production. SQLite works out of the box.
- For Gmail: a Google account and a Google Cloud project (free) — see below.

## Quick start on Kali Linux

```bash
sudo apt update && sudo apt install -y python3 python3-venv python3-pip unzip
unzip ApplyFlow.zip && cd ApplyFlow
bash scripts/setup_kali.sh               # venv, dependencies, .env with fresh keys, database
source .venv/bin/activate
python -m app.cli create-user           # choose a username + 12+ character password
uvicorn app.main:app --reload           # open http://127.0.0.1:8000
```

Prefer to do it by hand? These are the same steps:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt          # add -r requirements-dev.txt for tests
cp .env.example .env && chmod 600 .env
python -m app.cli generate-key           # paste the three values into .env
python -m app.cli init-db
python -m app.cli create-user
uvicorn app.main:app --reload
```

## Setup on Windows / macOS / other Linux

**macOS / Linux**
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m app.cli generate-key     # copy into .env
python -m app.cli init-db && python -m app.cli create-user
uvicorn app.main:app --reload
```

**Windows (PowerShell)**
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
Copy-Item .env.example .env
python -m app.cli generate-key        # copy into .env
python -m app.cli init-db
python -m app.cli create-user
uvicorn app.main:app --reload
```
The `tzdata` dependency supplies time-zone data on Windows.

## Environment variables

Everything is configured through environment variables or a `.env` file in the project root. Real environment variables take precedence.

| Variable | Default | Purpose |
|---|---|---|
| `APPLYFLOW_ENV` | `development` | `production` turns on startup safety checks, hides the API docs and enforces the setup token |
| `APPLYFLOW_BASE_URL` | `http://127.0.0.1:8000` | Public URL. **Must be `https://` in production.** The OAuth redirect URI is `<BASE_URL>/gmail/callback`. Cookies are `Secure` when this is https |
| `APPLYFLOW_SECRET_KEY` | dev placeholder | Signs session cookies (≥32 random characters). Required in production |
| `APPLYFLOW_ENCRYPTION_KEY` | derived in dev | Fernet key that encrypts OAuth tokens and TOTP secrets at rest. Required in production |
| `APPLYFLOW_ENCRYPTION_KEYS_OLD` | — | Comma-separated old keys, only during [key rotation](docs/SECURITY.md#key-rotation) |
| `APPLYFLOW_SETUP_TOKEN` | — | Needed to create the owner account through the web UI in production |
| `DATABASE_URL` | SQLite in data dir | e.g. `postgresql+psycopg://user:pass@host:5432/applyflow` |
| `APPLYFLOW_DATA_DIR` | `./data` | Private directory for the SQLite DB, resumes, import staging and backups (created with mode 700) |
| `APPLYFLOW_TIMEZONE` | `Asia/Kolkata` | Used for “today”, daily caps, scheduling and display |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | — | OAuth client of type *Web application* |
| `GOOGLE_CLIENT_SECRETS_FILE` | — | Alternative: path to the downloaded client JSON |
| `GMAIL_SYNC_ENABLED` | `true` | Requests `gmail.readonly` for reply/bounce sync and Sent-folder checks before retries |
| `GMAIL_DRAFTS_ENABLED` | `true` | Requests `gmail.compose` for “draft only” mode |
| `SCHEDULER_ENABLED` | `true` | In-process scheduler (discovery, reminders, sync, campaign automation). Run it in exactly one process |
| `DISCOVERY_HOUR` | `7` | Local hour for the daily discovery run |
| `GMAIL_SYNC_MINUTES` | `15` | Minutes between reply/bounce syncs (5–120). A sync also runs right before any automated follow-up |
| `CAMPAIGN_TICK_MINUTES` | `1` | Minutes between campaign-automation checks (1–60). The server runs them itself, with or without the website open. Sends only for campaigns you approved and activated, with automation enabled in Settings and Live mode ON |
| `AUTO_MIGRATE` | `true` | Runs `alembic upgrade head` on startup |
| `APPLYFLOW_CONTACT_EMAIL` | — | Optional contact added to the discovery User-Agent |
| `MAX_RESUME_MB` / `MAX_IMPORT_MB` | `5` / `10` | Upload limits |
| `SESSION_MAX_AGE_HOURS` | `12` | Session lifetime |
| `LOGIN_RATE_LIMIT` / `LOGIN_RATE_WINDOW_SECONDS` | `5` / `900` | Login throttling per IP |
| `APPLYFLOW_DEMO_MODE` | `false` | Allows `cli seed-demo`. Refused in production |

## Database & owner account

```bash
python -m app.cli init-db            # creates or upgrades the schema (Alembic) + default templates
python -m app.cli create-user        # creates the single owner account
python -m app.cli create-user --reset-password [--disable-totp]   # recover access
python -m app.cli check-config       # validates configuration
```
In development you can also open `/setup` in the browser once, before any account exists. In production `/setup` requires `APPLYFLOW_SETUP_TOKEN`, so nobody else can claim a freshly deployed instance.

Migrations live in `alembic/versions`. A test verifies that the migrated schema exactly matches the models.

## Gmail OAuth setup (Google Cloud Console)

ApplyFlow sends through **your own** Gmail account using the official Gmail API. It never uses your Gmail password or an App Password.

1. Open <https://console.cloud.google.com/> and **create a project** (e.g. “ApplyFlow”).
2. **APIs & Services → Library →** search for **Gmail API → Enable**.
3. **Google Auth Platform / OAuth consent screen:**
   - User type **External** (personal Gmail) or **Internal** (Workspace domain).
   - App name, your support email, developer contact email.
   - **Data access / Scopes:** add `…/auth/gmail.send`. If sync is enabled, add `…/auth/gmail.readonly`. If draft mode is enabled, add `…/auth/gmail.compose`.
   - **Audience / Test users:** while the app is in *Testing*, add your own Gmail address as a test user.
4. **Clients → Create client → Web application.**
   - **Authorized redirect URI:** `APPLYFLOW_BASE_URL` + `/gmail/callback`, for example
     `http://127.0.0.1:8000/gmail/callback` locally or `https://jobs.example.org/gmail/callback` in production. It must match character for character.
5. Copy the **Client ID** and **Client secret** into `.env` (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`). Alternatively, download the JSON, keep it outside the repository, and set `GOOGLE_CLIENT_SECRETS_FILE=/path/to/client_secret.json`.
6. Restart ApplyFlow → **Settings & Security → Gmail → Connect Gmail** → approve on Google's screen.

**Scopes and why each is requested**

| Scope | Google's class | Why | How to turn it off |
|---|---|---|---|
| `gmail.send` | sensitive | Send the emails you approve | Always requested |
| `gmail.readonly` | restricted | Detect replies and bounces in your sent threads, and check Sent before a retry so nothing is sent twice | `GMAIL_SYNC_ENABLED=false` (tracking becomes manual) |
| `gmail.compose` | restricted | Create Gmail drafts in “draft only” mode | `GMAIL_DRAFTS_ENABLED=false` (use test mode instead) |

**Publishing and verification constraints (as of late 2026):**
- In **Testing** status, at most 100 listed test users can authorise the app. **Their authorisations — including refresh tokens — expire seven days after consent**, so you'll need to click *Connect Gmail* again weekly. ApplyFlow shows a clear “reconnect Gmail” message when this happens.
- Switching to **In production** removes the 7-day expiry. Google normally requires verification for apps that request restricted scopes, but its rules list exceptions, including **personal use** and **development/testing**. A single-owner ApplyFlow instance is personal use. You may see an “unverified app” warning, which you can accept for your own app.
- Google's policies change. Re-check the current consent-screen rules in the Cloud Console before you publish.

## Running locally

```bash
source .venv/bin/activate
uvicorn app.main:app --reload            # http://127.0.0.1:8000
```
- Background jobs run inside the app process: daily discovery at `DISCOVERY_HOUR`, a catch-up check every hour, follow-up reminders every hour, Gmail sync every `GMAIL_SYNC_MINUTES`, and the campaign scheduler every `CAMPAIGN_TICK_MINUTES` (default 1 minute). **Only the campaign scheduler can send, and only campaigns you approved and activated** with automation enabled in Settings (off by default), the emergency stop off and Live mode on.
- To try the UI with labelled sample data, set `APPLYFLOW_DEMO_MODE=true` and run `python -m app.cli seed-demo`. Use a separate data dir and never use demo mode in production.

Useful CLI commands: `discover`, `sync-gmail [--full]`, `mark-followups`, `backup`, `restore <zip>`, `rotate-keys`, `scheduler` (standalone process). Run `python -m app.cli -h` for the full list.

## Job sources & scheduled discovery

Add sources under **Sources → Add a source**. Every source asks you to confirm that you reviewed its terms.

| Adapter | You provide | Notes |
|---|---|---|
| Greenhouse | board token (`boards.greenhouse.io/<token>`) | Official public Job Board API. Missing jobs are marked Expired |
| Lever | company slug (`jobs.lever.co/<slug>`), region us/eu | Official public Postings API |
| Ashby | board name (`jobs.ashbyhq.com/<name>`) | Official public Posting API |
| SmartRecruiters | company id (`jobs.smartrecruiters.com/<id>`) | Descriptions fetched only for title-matching jobs, capped per run |
| Remotive | category / search | Public API. Region-locked jobs are filtered unless your region is eligible |
| RSS / Atom | feed URL | robots.txt enforced |
| Careers page | page URL | Reads schema.org `JobPosting` JSON-LD only. robots.txt enforced. One page per run |
| Manual / CSV / XLSX | — | For sites that forbid automation (LinkedIn, Naukri, Indeed …): paste the URL or import a list |

**About 30–40 leads/day:** volume depends on how many companies you follow. Many Indian startups and product companies publish on Greenhouse, Lever, Ashby or SmartRecruiters, so adding 30–60 company boards that match your interests usually produces a steady stream. ApplyFlow shows the actual count and never pads it.

**Adding a new adapter:** see [docs/SOURCES.md](docs/SOURCES.md#adding-a-compliant-adapter). Subclass `SourceAdapter`, implement `build_url` and a pure `parse()`, add a saved fixture plus tests, and register it with `@register`.

## Test mode & a safe first send

The default mode is **Draft only**. Approving a draft creates it in your Gmail *Drafts* folder and nothing is sent. A safe progression:

1. **Connect Gmail** in Settings.
2. Create a draft (a job with a published recruitment email → *Create email draft*, or a contact you added with its public source URL).
3. Review the **Final preview**, tick the confirmation and approve. The email appears in Gmail Drafts. Open it there and check how it looks, including the attachment.
4. Switch to **Test mode** (Settings → Sending). Approving now sends a `[TEST]` copy **only to your own connected address**, and the real recipient is shown in the body.
5. When you're satisfied, switch to **Live**. This needs an explicit acknowledgement. Every send is still one email, one approval.

“Sent” in ApplyFlow means **accepted by Gmail**. No tool can guarantee inbox placement, opens or replies. For `@gmail.com` addresses Google manages SPF/DKIM/DMARC, so you don't configure anything. You only need those records if you send from a **custom domain** through Google Workspace, in which case follow Google's sender guidelines for that domain.

## Production deployment

ApplyFlow is a single-owner app. Run **one** app process (the scheduler must run exactly once) behind an HTTPS reverse proxy.

### Option A — Docker Compose (PostgreSQL + Caddy with automatic HTTPS)
```bash
# on a VPS with Docker, DNS A/AAAA record of jobs.example.org pointing to it
git clone <your-private-repo> ApplyFlow && cd ApplyFlow     # or upload the ZIP
cp .env.example .env && chmod 600 .env
python3 -m app.cli generate-key   # or generate the values elsewhere; paste into .env
# In .env set: APPLYFLOW_ENV=production, APPLYFLOW_BASE_URL=https://jobs.example.org,
#              APPLYFLOW_DOMAIN=jobs.example.org, POSTGRES_PASSWORD=<strong>, Google OAuth values
docker compose up -d --build
docker compose exec app python -m app.cli create-user
```
Caddy obtains and renews certificates automatically (ports 80 and 443 must be reachable). Persistent volumes are `pgdata` (database), `appdata` (resumes, backups) and `caddydata` (certificates).

### Option B — systemd + nginx (no Docker)
```bash
sudo useradd --system --home /opt/ApplyFlow applyflow
sudo mkdir -p /opt/ApplyFlow && sudo chown applyflow: /opt/ApplyFlow
# copy the project to /opt/ApplyFlow, then as the applyflow user:
python3 -m venv .venv && .venv/bin/pip install -r requirements-postgres.txt
cp .env.example .env && chmod 600 .env    # production values
.venv/bin/python -m app.cli init-db && .venv/bin/python -m app.cli create-user
sudo cp deploy/applyflow.service /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now applyflow
sudo cp deploy/nginx-applyflow.conf /etc/nginx/sites-available/applyflow   # edit the domain
sudo ln -s /etc/nginx/sites-available/applyflow /etc/nginx/sites-enabled/ && sudo certbot --nginx -d jobs.example.org
```

### Option C — Railway (Dockerfile + Railway PostgreSQL)
- Railway builds the repo's `Dockerfile` and runs one uvicorn worker on port 8000 (set the service's target port to 8000).
- Add the Railway PostgreSQL plugin and reference its `DATABASE_URL` in the app service (`postgres://…` is converted to the psycopg driver automatically).
- **Attach a Railway volume mounted at `/data`** (`APPLYFLOW_DATA_DIR=/data`). Without it, uploaded resume PDFs are lost on every redeploy; Resume PDFs are also stored in PostgreSQL (since 1.1.0), so uploads survive redeploys either way; a resume uploaded before that and lost shows *PDF missing* with a **Replace PDF** button.
- Keep `AUTO_MIGRATE=true` so Alembic migrations run on start, or run `python -m app.cli init-db` yourself. Upgrade steps: [docs/UPGRADE.md](docs/UPGRADE.md).

**Production checklist:** `APPLYFLOW_ENV=production`, https `APPLYFLOW_BASE_URL`, random secret and encryption keys, PostgreSQL (or SQLite on a persistent disk), a persistent `APPLYFLOW_DATA_DIR`, the production redirect URI added to the Google OAuth client, scheduled backups, and a single uvicorn worker (`--workers 1`). If you want more web workers, set `SCHEDULER_ENABLED=false` on them and run `python -m app.cli scheduler` as one separate process.

## Hosting options & free-tier limits

ApplyFlow needs an always-on process (for the scheduler), persistent storage (resumes, and SQLite if you use it) and HTTPS. Free tiers change often and none is guaranteed to stay free, so check current terms.

| Option | Fit | Limitations to know |
|---|---|---|
| **Your own laptop / Kali box** | Great for personal use (free) | Only reachable locally unless you add a tunnel. Discovery runs only while it's on |
| **Small VPS** (any provider's cheapest tier; some clouds offer an always-free VM if you qualify) | **Recommended** for hosting: Docker Compose above, full control | Usually low monthly cost. You maintain OS updates and backups |
| **PaaS free web tiers** (e.g. Render free web services) | Demo only | Render documents that free web services **spin down after 15 minutes idle** and use an **ephemeral filesystem**, so the scheduler stops while asleep and local files (SQLite, resumes) are lost on restart. Use a paid instance with a persistent disk, or external Postgres plus durable storage |
| **Managed PostgreSQL free tiers** | OK for the DB | Storage caps and possible expiry or sleep. Resumes still need a persistent disk |

## Backup, restore & updates

- **Backup:** Settings → Data & privacy → *Download backup*, or `python -m app.cli backup [--output file.zip]`. The ZIP holds all tables plus resume files. **It never contains your login or Gmail tokens.** Store it privately; it does contain personal data. Example cron job for 02:30 every day: `30 2 * * * cd /opt/ApplyFlow && .venv/bin/python -m app.cli backup`.
- **Restore:** Settings → *Restore* (type `RESTORE`), or `python -m app.cli restore file.zip`. This replaces all data and keeps your login. Reconnect Gmail afterwards.
- **PostgreSQL:** you can additionally use `pg_dump` / `pg_restore`.
- **Update:** back up → replace the code (keep `.env` and `data/`) → `pip install -r requirements.txt` → `python -m app.cli init-db` (migrations) → restart. Hosted on Railway? Follow [docs/UPGRADE.md](docs/UPGRADE.md).

## Troubleshooting

| Symptom | Fix |
|---|---|
| **`redirect_uri_mismatch`** from Google | The URI in the Cloud Console must equal `APPLYFLOW_BASE_URL + /gmail/callback` exactly (scheme, host, port, no trailing slash). Settings → Gmail shows the value ApplyFlow uses |
| “OAuth state missing/expired” | Finish the Google screen within 10 minutes in the same browser, and make sure cookies aren't blocked. Behind a proxy, `APPLYFLOW_BASE_URL` must be the public https URL |
| “Gmail authorization expired or was revoked” | Testing-mode tokens expire after 7 days, or you revoked access → *Connect Gmail* again |
| `access_denied` / “app not verified” | Add yourself as a test user (Testing), or accept the unverified-app screen for your own app |
| Gmail `429` / quota errors | Google enforces its own daily sending limits and API quotas. ApplyFlow does not retry automatically; wait and retry manually. Keep the daily cap low |
| Draft stuck in “unknown” | The previous attempt timed out. On the next approval ApplyFlow searches Sent for the Message-ID before sending. Check Gmail Sent yourself if sync is disabled |
| Source error “Disallowed by robots.txt” | The site does not permit automated access. The source is paused; use manual import |
| Source error “No schema.org JobPosting data” | The careers page has no structured data. Use the company's ATS adapter or manual import |
| Source HTTP 404 | Wrong board token or slug. Open the public board URL in a browser to confirm |
| `no such table` / migration errors | Run `python -m app.cli init-db`. On PostgreSQL, check that `DATABASE_URL` uses `postgresql+psycopg://` |
| Permission denied on `data/` | The app user needs write access to `APPLYFLOW_DATA_DIR` (and `ReadWritePaths` in systemd) |
| “Refusing to start in production” | Fix the listed variables (keys, https base URL, demo mode off) |
| Locked out | `python -m app.cli create-user --reset-password --disable-totp` |

## Security checklist before going public

- [ ] `APPLYFLOW_ENV=production`, random `APPLYFLOW_SECRET_KEY` and `APPLYFLOW_ENCRYPTION_KEY`, `.env` is `chmod 600` and not in git
- [ ] HTTPS only (Caddy/nginx); `APPLYFLOW_BASE_URL` is https; only ports 80/443 are open
- [ ] Owner created via the CLI (or with `APPLYFLOW_SETUP_TOKEN`); a strong passphrase; **TOTP enabled**
- [ ] PostgreSQL password is strong and the database isn't exposed publicly
- [ ] `APPLYFLOW_DATA_DIR` is on a persistent, private disk; backups are scheduled and stored privately
- [ ] The Google OAuth client lists only your production redirect URI; test users or publishing status as intended
- [ ] Send mode reviewed; daily cap kept small; demo mode off
- [ ] OS and dependencies updated regularly (`pip install -U -r requirements.txt`, then run the tests)

More detail: [docs/SECURITY.md](docs/SECURITY.md).

## Development: tests, lint, build

```bash
pip install -r requirements-dev.txt
pytest                 # 338 tests, no network access needed (Gmail and websites are mocked)
ruff check . && ruff format --check .
mypy app
make build             # compiles CSS if npm exists, byte-compiles, migrates a scratch DB, checks config
cd frontend && npm install && npm run build:css    # rebuild Tailwind CSS after template changes
```

## What needs your own credentials

These features are fully implemented but need **your** Google OAuth client and a connected Gmail account. They were tested against mocked Google endpoints, not live Gmail:
- Gmail connect/disconnect, draft creation, test sends, live sending
- Reply, bounce and opt-out sync
- Follow-up threading in Gmail

Hosting, the domain, DNS and certificates need your own provider and domain.

Discovery was verified against saved API/feed fixtures and mocked HTTP. Live job sources depend on the board tokens you add and on each site's availability and terms.

---
Licensed under the [MIT License](LICENSE). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) (note: PyMuPDF is AGPL-3.0, which matters only if you run ApplyFlow as a service for other people).
