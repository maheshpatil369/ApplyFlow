# Job sources & compliance

ApplyFlow only reads job data in ways the publisher offers for this purpose. Terms change. **You** are responsible for
confirming that a source permits your use. The *Add source* form asks you to confirm this.

## Priority order
1. Official company career pages and their public ATS job-board APIs (Greenhouse, Lever, Ashby, SmartRecruiters).
2. Public RSS/Atom feeds and job APIs whose terms allow personal use (e.g. Remotive's public API).
3. Public listing pages only when their terms and robots.txt allow automated access (careers-page JSON-LD adapter).
4. Your own lists: manual URL entry, CSV/XLSX import.

## Not supported, by design
LinkedIn, Indeed, Naukri, Glassdoor and any site whose terms, login walls, anti-bot controls or robots.txt forbid
automated access. ApplyFlow has no proxy rotation, stealth headers, CAPTCHA solving or login automation. For jobs
found on those sites, open the posting yourself, then use **Job Discovery → Add job manually** with the official URL.

## Built-in adapters

| Adapter | Endpoint | Access type | robots.txt | Complete listing? | Notes |
|---|---|---|---|---|---|
| `greenhouse` | `boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | documented public API | n/a (API) | yes → missing jobs marked Expired | 1 request/run |
| `lever` | `api.lever.co/v0/postings/{company}?mode=json` (`api.eu.lever.co` for EU) | documented public API | n/a | yes | uses `workplaceType`, `salaryRange` when present |
| `ashby` | `api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true` | documented public API | n/a | yes | skips `isListed: false` |
| `smartrecruiters` | `api.smartrecruiters.com/v1/companies/{id}/postings` | documented public API | n/a | no (first page) | detail requests only for title-matching jobs, max `max_details` (default 20) per run |
| `remotive` | `remotive.com/api/remote-jobs?category=…` | public API | n/a | no | always links back to Remotive; low frequency; region-locked jobs filtered |
| `rss` | any feed URL | publisher feed | **enforced** | no | optional “Company: Title” parsing |
| `careers_page` | a single careers page | schema.org `JobPosting` JSON-LD | **enforced** | no | no crawling and no JavaScript; errors if the page has no structured data |
| `manual` | — | user-provided | — | — | manual entries and CSV/XLSX imports |

### Behaviour common to all adapters
- User-Agent `ApplyFlow/1.0 (personal job search assistant; contact: …)`. There's no browser impersonation.
- Per-host minimum interval (default 2–5 s, raised by `Crawl-delay`), 20 s timeout, 6 MB response cap.
- **robots.txt** (RFC 9309): 2xx → rules applied; 4xx → no rules (allowed); 5xx or network error → treated as disallowed.
  A disallowed URL pauses the source automatically and it cannot be resumed until the policy changes.
- HTTP 429 → the run stops and the next run is delayed by Retry-After (at least one hour). 401/403 → error, with no retry.
- 5 consecutive failures → auto-paused with the reason shown in the source health panel.
- Original job URL, source listing URL, first-seen and last-checked dates are stored for every job.

## Finding company boards
Open a company's careers page and look at the application links:
`boards.greenhouse.io/<token>` · `jobs.lever.co/<slug>` · `jobs.ashbyhq.com/<board>` · `jobs.smartrecruiters.com/<id>`.
Add that identifier as a source. Following 30–60 companies that hire freshers in your stack usually gives enough
daily volume. ApplyFlow reports the real number either way.

## Adding a compliant adapter

1. Read the source's terms and API docs. Proceed only if they allow this use.
2. In `app/sources/adapters.py`:

```python
@register
class ExampleAdapter(SourceAdapter):
    adapter_type = "example"
    label = "Example Jobs (official API)"
    kind = "official_api"  # or "feed" / "careers_page"
    requires_robots = False  # True for anything crawl-like
    complete_listing = False  # True only if the endpoint lists every open job
    terms_notes = "Why this is allowed + link to the terms."
    config_fields = [ConfigField("company", "Company id")]

    def build_url(self, config):
        return f"https://api.example.com/jobs?company={_slug(config['company'])}"

    def parse(self, payload, config, listing_url):  # pure function: easy to test
        data = _loads(payload)
        return [
            RawJob(
                external_id=str(j["id"]),
                title=j["title"],
                company=j["company"],
                job_url=j["url"],
                location=j.get("location", ""),
                description=html_to_text(j.get("description", "")),
                posted_at=parse_iso(j.get("posted")),
                listing_url=listing_url,
            )
            for j in data["jobs"]
            if j.get("url")
        ]
```
3. Save a real (anonymised) response under `tests/fixtures/` and add parse tests to `tests/test_sources.py`.
4. Never fill in missing fields with guesses. Leave them empty and the UI will show “Not listed”.
