# Changelog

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
