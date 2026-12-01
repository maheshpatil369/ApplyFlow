# Security & privacy

ApplyFlow is designed for **one owner**. If it is reachable on the internet, only the authenticated owner can view
data or trigger sends, and it cannot be used as an open mail relay: every email goes to a stored contact, through a
reviewed draft, after an explicit approval tied to the exact content.

## Controls

| Threat | Control |
|---|---|
| Password guessing | Argon2id hashes; per-IP and per-username rate limits (5 attempts / 15 min by default); optional TOTP (RFC 6238, secret encrypted at rest) |
| Session theft | Signed cookie `HttpOnly`, `SameSite=Lax`, `Secure` when the base URL is https; 12 h max age; `session_version` revokes all sessions on password change or “sign out everywhere” |
| CSRF | Synchronizer token on every POST (form field or `X-CSRF-Token` header for HTMX). The OAuth flow uses a separate single-use, 10-minute `state` plus PKCE (S256) |
| XSS | Jinja2 autoescaping; strict CSP `script-src 'self'` with no inline scripts or handlers; htmx `allowEval:false`; email HTML generated from escaped text |
| Clickjacking | `frame-ancestors 'none'` + `X-Frame-Options: DENY` |
| Open redirect | `next=` limited to same-site paths; “Open official application” only redirects to stored http(s) job URLs |
| Injection | SQLAlchemy parameterised queries; email header injection rejected; CSV/XLSX export neutralises `= + - @` formulas |
| File uploads | Resume: `.pdf` extension + `%PDF-` magic + size cap + PyMuPDF parse + page cap + no encrypted PDFs; stored under a random UUID name in the private data dir (mode 0700/0600), never under `/static`; downloads require login and are SHA-256 verified. Imports: `.csv/.xlsx/.pdf` only, size cap, staged under UUID names and deleted after commit. Backups: ZIP entries are allow-listed (no zip-slip) |
| Secrets at rest | Gmail refresh/access tokens and TOTP secrets are encrypted with Fernet (`APPLYFLOW_ENCRYPTION_KEY`). Tokens are never logged (log redaction filter), never sent to the browser, never in backups |
| Misconfiguration | In production the app refuses to start without random secret and encryption keys, an https base URL and demo mode off; `/setup` requires `APPLYFLOW_SETUP_TOKEN`; API docs are disabled |
| Email abuse | No bulk send; daily cap (≤ 50); re-contact cooldown; follow-up limit; suppression of DNC, bounced and invalid contacts; unverified (no provenance) addresses cannot be sent to; no tracking pixels; no evasion of Gmail limits |
| Scraping abuse | Only documented APIs, feeds and JSON-LD; robots.txt enforced for crawl-type adapters; polite rate limits; no proxies, stealth headers or CAPTCHA bypassing |
| SSRF (company research) | Domains are normalised (no IPs, `localhost`, `.local`, `.internal`); every request and every redirect hop must resolve only to public addresses on ports 80/443 with no credentials; the connected peer address is re-checked (DNS rebinding); 2 MB cap, 15 s timeout, robots.txt honoured; research is rate-limited (12 runs / 10 min) |
| Automated sending | Off by default; needs the global opt-in (with acknowledgement), campaign approval bound to each email's SHA-256, explicit activation after a summary, and Live mode. Editing an approved email pauses the campaign. Global emergency stop. Caps per campaign and per day; DB lease = one scheduler; atomic per-email claim; ambiguous results are reconciled against Gmail Sent before any retry and never blindly re-sent |
| Recipient provenance | Typed HR addresses are stored with your provenance note/URL; suppressed (do-not-contact, bounced, invalid) addresses are refused; duplicate outreach requires explicit confirmation |

Security headers on every response: `Content-Security-Policy`, `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`,
`Cache-Control: no-store` (pages), and `Strict-Transport-Security` when served over https.

## Key rotation

1. Generate a new key: `python -m app.cli generate-key` (use the `APPLYFLOW_ENCRYPTION_KEY` line).
2. Set `APPLYFLOW_ENCRYPTION_KEYS_OLD=<current key>` and `APPLYFLOW_ENCRYPTION_KEY=<new key>`; restart.
   Both keys can decrypt (MultiFernet) and new writes use the new key.
3. Run `python -m app.cli rotate-keys` to re-encrypt stored secrets with the new key.
4. Remove the old key from `APPLYFLOW_ENCRYPTION_KEYS_OLD`; restart.

To rotate `APPLYFLOW_SECRET_KEY`, change it and restart. All sessions end and you log in again.
If the encryption key is lost, stored Gmail tokens and TOTP cannot be decrypted. Reconnect Gmail and reset TOTP with
`python -m app.cli create-user --reset-password --disable-totp`.

## What never goes into git or the ZIP

`.env`, OAuth client JSON files, tokens, `data/` (database, resumes, imports, backups), caches and virtualenvs.
See `.gitignore`.

## Privacy & data deletion

- All data stays in your database and data directory. The only outbound connections are the job sources you add and
  Google's OAuth/Gmail endpoints.
- **Settings → Data & privacy** provides exports, backups, and deletion of jobs, of contacts, or of everything
  (your login is kept).
- Deleting a resume removes its file. Disconnecting Gmail revokes the token at Google and wipes it locally.
- The audit log records logins, approvals, sends, settings and data operations, without secrets.
- Company research only reads the company's own public pages and official job-board APIs; it never collects personal
  email addresses.

## Reporting

This is a personal project template. If you find a vulnerability in your deployment, rotate your keys, revoke the
Gmail token in your Google account (Security → Third-party access) and update.
