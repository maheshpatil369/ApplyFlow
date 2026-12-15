# Changelog

## Unreleased

### Added — Auto Apply page and Chrome extension
- **Auto Apply** page (new sidebar entry after Applications): personal, professional, salary, job-preference and
  work-authorisation answers, plus **Smart Answer Rules** (Yes / No / Ask me / custom text) for common questions and your
  own. Name, email, phone, links, education, skills, locations and work modes are the existing profile fields, not copies.
  Details found in your uploaded resume are offered as suggestions to review, never saved silently.
- **Chrome extension** (`extension/`, Manifest V3): connects with a one-time code from the Auto Apply page (only a hash
  is stored; revocable; 90-day expiry), reads the form, fills what it knows, lists everything else for review, uploads
  the chosen ApplyFlow resume, ticks consent boxes only when you tick them in the popup, and submits only after you
  confirm. An application is recorded as Applied only when the site confirms it; CAPTCHA/OTP pages are left to you.
- Extension API under `/api/ext/*` (bearer token, rate limited) and migration `0007` (`auto_apply_settings`,
  `answer_rules`, `extension_tokens`, `autofill_runs`).

### Added — Company directory from Excel, tracker, reminders, offline mode
- **Excel company import** (Companies → Import Excel, or `python -m app.cli import-companies FILE…`): reads every sheet,
  recognises company, HR-contact, vacancy and application-tracker sheets by their headers, previews statistics and
  per-row errors before saving, and merges re-imports (fills blanks only unless "replace" is ticked). Placeholder text
  such as "Not in source" is never stored as data. Imported contacts are marked as unverified.
- **Company Directory**: grid/table views, filters (city with Bangalore/Bengaluru aliases, industry, type, startups,
  skill, role, not applied yet, has contacts/openings), quick links, directory fields on each company page.
- **Recommended companies**: companies you haven't applied to, ranked with every point explained.
- **Company picker** on new applications (searches name, city, industry, type) with job link, description, deadline,
  resume and status; duplicate applications (same company + title) open the existing record instead.
- Statuses **To Apply** and **On Hold**; **Timeline** view with company-wise history; calendar shows deadlines and reminders.
- **Reminders** page: your own reminders plus deadlines, interviews and follow-ups in one agenda.
- Dashboard **Career progress**: pipeline counts, companies applied to, monthly chart, upcoming items, companies by city.
- Quick actions on companies and applications: careers/job links, Gmail compose (opens Gmail; nothing is recorded as
  sent), HR email / referral / follow-up generators, reminders, copy company info.
- **Offline mode**: the service worker caches the app shell; `/offline` lets you search companies, view details, add
  companies, applications and reminders, and change statuses and notes from a copy kept in IndexedDB. Changes sync
  automatically (idempotent ops, duplicate merging, conflicts reported with the server value kept). Sending email,
  imports and other server actions are blocked offline. Header shows Online / Offline / Syncing.
- **Navigation stability**: unsaved form text survives Back/Forward and failed saves; repeated submits are ignored
  while the first is running; pages restored from the back/forward cache reload with current data; background
  request errors show a message.
- Migration `0006`.

### Fixed
- Excel dry-run previews on SQLite could keep rows (pysqlite savepoint behaviour); the importer now opens the
  transaction explicitly.

### Added — Job Alert merged into ApplyFlow
- **New job sources** ported from Job Alert: Workday (NVIDIA, Salesforce, Adobe, Intel, Walmart…), Oracle Recruiting
  (JPMorgan Chase, Oracle, Texas Instruments…), amazon.jobs and Google Careers — robots.txt enforced, Workday ≥ 4 s apart.
- **Company directory** (~145 companies, shared `companies.json`) and **add from any job link** on the Sources page.
- **Referral Finder**: LinkedIn people searches (alumni, same role, leads, recruiters, HR) per company/job; save people
  with LinkedIn URL, designation, related jobs, notes and a relationship status.
- **Message Studio**: connection notes, referral requests, cold messages, HR emails, follow-ups and alumni messages in
  five styles from your real data; edit, copy, regenerate, counters, history, templates. Never sends anything.
- **Application stages** (10), Kanban board, calendar/agenda, application method / resume / contact per application.
- **Interview Prep**: rounds, checklist, generated practice questions, saved answers.
- Dashboard: matching jobs, interviews, referrals requested/responded, success rate, overdue follow-ups, quick actions.
- Global copy buttons (`data-copy`) with toast feedback; button-level confirmation dialogs.
- Migration `0005` (backfills stages and contact statuses from existing data).

### Changed
- Sidebar regrouped: Find work · Network · Track · Email · Insights.
- Contacts can be saved with only a LinkedIn URL; such contacts cannot be emailed until an address is added.

### Fixed
- The adapter registry could be left incomplete if an adapter module was imported before the registry was first used.

### Added (earlier, unreleased)
- **Smart Email** (top bar): type a company website, careers link or a rough message ("email hr@acme.com about the
  backend role, I built …"). ApplyFlow reads their homepage, careers page and job board, picks the opening that fits
  you, compares their stack with your profile and resume skills, and writes a short, casual email from your real data
  (opening title, shared skills, a resume project line, your own sentence). No AI: rule-based, with varied wording per
  company and a Rewrite button. The email is fully editable.
- **Send queue with toast notifications**: "Send" creates the draft right away (all Quick Send checks apply) and sends
  it about 60 s later, one at a time. Toasts at the bottom right show research progress, the countdown, your place in
  the queue, Send now / Cancel, and the result. An email edited during the wait is not sent unseen.
- Links to other websites open in a new tab; ApplyFlow pages stay in the same tab.

## 1.1.0 — 2026-12-01
HR outreach, company research and opt-in campaign automation; Gmail reliability fixes; theme and UI redesign.
Details, the list of issues found and the Railway upgrade steps: [docs/UPGRADE.md](docs/UPGRADE.md).

### Added
- **HR Outreach**: company + one or more HR emails + one or more positions → one personalised email per position with the
  best-matching resume, provenance for typed addresses, duplicate-outreach detection, previous-communication lookup.
- **Company Research**: SSRF-safe reading of the official website and careers page, Greenhouse/Lever/Ashby/SmartRecruiters
  detection via official APIs, schema.org openings, application URLs, per-field provenance, company status and timeline.
- **Role matching**: transparent skills/experience/projects/location/role breakdown; best and second-best positions.
- **Campaign Automation** (off by default): approval bound to each email's SHA-256, send-now, test copies, activation
  summary, schedules (one-time, daily, every 2–7 days; default every 2 days), max attempts/day, pause/resume/cancel,
  per-thread pause/postpone/stop, global emergency stop, DB lease so only one scheduler runs.
- Automatic stopping on reply (per conversation), opt-out, hard bounce, do-not-contact/invalid, max attempts, Gmail
  authorization expiry; caps and Gmail rate limits defer to the next day.
- **Email Tracking** dashboard with evidence-based statuses, filters and per-email timelines; follow-up views
  (pending, scheduled, overdue, sent) with reschedule/pause/stop.
- Dashboard cards and weekly charts from stored records; 12-section navigation; contextual help on advanced features.
- Migration `0002` (additive). Settings: `GMAIL_SYNC_MINUTES`, `CAMPAIGN_TICK_MINUTES`.

### Added (follow-up)
- Resume PDFs are also stored in the database (migration `0003`, backfilled from disk), so a redeploy without a
  persistent volume can no longer lose them; **Replace PDF** re-uploads a resume in place (campaign links kept);
  missing PDFs are flagged on the Resumes page.
- **Settings → Resume check**: *Approve all* (always use the best-matching resume, never ask) or *Match strictly*
  (ask when unsure, the default).

- **Settings → Version** (bottom of the page): the website version goes up by 0.1 with every new deployment /
  commit / code change (v0.1, v0.2 … v0.9, v1.0 …), with the deploy date and time shown smartly ("Today, 4:05 PM ·
  12 minutes ago"), the commit, and the release history. Migration `0004` (`app_releases`).

- **Live/Draft toggle in the header**: a colourful On/Off switch (green *Live ON*, blue *Live OFF · Draft mode*, amber for
  Test mode). Turning Live ON asks for confirmation and needs a connected Gmail; turning it OFF is immediate and pauses
  automated sending. Audited.
- **Typing suggestions** on form fields (max 8 shown, keyboard + mobile friendly, light/dark): hiring positions, company,
  domain, HR emails, where the address came from, skills, cities, education, keywords, contact titles, and the
  Tracking/Follow-up filters. Your own data comes first (past positions, discovered job titles, companies, contacts),
  then common values.

- **Live date & time** under the ApplyFlow logo (and in the top bar on phones), in the configured time zone (IST),
  synchronised to the server's clock so a wrong device clock can't mislead you.
- **Scheduling only from now onward**: start dates/times (new campaign, edited schedule, postponing a thread, follow-up
  reminder dates) can't be in the past — blocked in the browser (past picks move forward with a notice) and rejected by
  the server. The default start tracks the current time (next 5-minute mark at least 5 minutes ahead).
- **Will it send on time?** checklist on every campaign (automation on, Live ON, Gmail connected, approved, activated,
  server scheduler alive) with the next send time and countdown.

- **Quick Send** (pop-up, from the top bar, Dashboard and HR Outreach): only an email and a position/role are needed.
  It records the address as provided by you, creates a provisional company from the email's domain (not for
  Gmail/Yahoo/… addresses), writes the email from your profile and best-matching resume with the new
  "Quick Send — short intro" template and then follows the sending mode (Live → sent, Draft → Gmail draft, Test → copy
  to yourself). Anything needing attention is kept as a draft with the reason. HR Outreach is unchanged.

### Changed
- The campaign scheduler now checks **every minute** (was 5), so emails go out within about a minute of their time,
  by the server, whether or not the website is open. Idle ticks do nothing; pre-send Gmail syncs are rate-limited.
- A start time that passes while you review a campaign now means "start now" at activation.

- **Settings → Audit log** now shows the whole history (every entry was already kept, only the newest 60 were
  shown) with live search (all words must match: action, details, item, who, IP), filters for type, who and date range,
  paging, links to the related draft/campaign/company/contact, and a CSV download of the filtered entries.

### Fixed
- **New buttons could look dead after an update** (e.g. Quick Send did nothing): static files had no cache headers, so a
  browser could keep running an old `app.js` while the page HTML was new. Scripts and stylesheets are now loaded from
  content-hashed URLs (`app.js?v=…`, cached for a year, impossible to be stale); unversioned static URLs always revalidate.
- Several `back=` redirects after form posts accepted `//host`-style paths; all now go through one same-site check.
- Gmail sync stuck forever on a deleted message; full-resync errors not recorded; wrong reply timestamps (timezone);
  Gmail-draft-sent detection with a new Message-ID; replies in a new thread missed; expired authorization not surfaced.
- Interrupted sends stuck in `sending`; blind re-send after an ambiguous attempt without read access; missing resume
  files detected only at send time; follow-up `References` chain; overlapping syncs.
- `make build` migrated the database from `.env` instead of a scratch DB; lint/format errors.
- Dark mode rebuilt on theme tokens (no light flash, every component themed); helper icons no longer on every control.

## 1.0.0 — 2026-11-28
First complete release.

### Added
- FastAPI + Jinja2 + HTMX app with locally compiled Tailwind CSS, responsive layout and 12-section navigation.
- Owner authentication (argon2, optional TOTP, session revocation, rate limiting, CSRF, strict CSP, production config checks).
- Onboarding wizard and editable preferences (roles, experience, locations, work modes, skills, keywords, daily target).
- Discovery engine with Greenhouse, Lever, Ashby, SmartRecruiters, Remotive, RSS/Atom and careers-page JSON-LD
  adapters, robots.txt enforcement, rate limits, health dashboard, pause/resume and run history.
- Normalisation, conservative deduplication, expiry detection, deterministic relevance scoring with explanations.
- Resume library with PyMuPDF extraction, parsed skills/projects/experience, role tags and deterministic matching.
- Email Studio: rule-based templates with missing-variable handling, lint, plain text + HTML, revision history.
- Gmail OAuth 2.0 (PKCE, state validation, encrypted tokens, minimal scopes) with draft-only, test and live modes.
- Approval-bound idempotent sending: content hash, atomic claim, Message-ID reconciliation, attempt limit.
- Follow-up Manager (1–7 days, filters, threaded drafts, uniqueness, exclusions) and hourly reminders.
- Gmail sync (history cursor + full-resync fallback), reply/auto-reply/bounce/opt-out classification and correction.
- CSV/XLSX/PDF import with mapping and preview; CSV/XLSX export; backup/restore; data deletion; audit log; analytics.
- Alembic migration, CLI, Dockerfile, docker-compose (PostgreSQL + Caddy), systemd/nginx examples, Kali setup script.
- 172 automated tests (no network).
