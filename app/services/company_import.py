"""Excel company-database import: every sheet of a workbook, column names recognised automatically.

Each sheet is classified by its header row:

* **companies**  - a company-name column plus at least two company-detail columns (website, careers, city, ...)
* **contacts**   - a company-name column plus a contact email / contact name column
* **vacancies**  - a job-title column plus a job/application link (stored as job postings, origin "import")
* **applications** - company + role + a status or applied-date column (your own tracker)

Anything else (study plans, dashboards, notes) is skipped and listed with the reason. The same company appearing in
several sheets (or several files) is merged: by the sheet's own company ID within a file, then by website domain, then
by normalised name. Placeholder values such as "Not in source", "Not stated" or "LinkedIn company search" are treated
as empty: nothing is guessed. Existing values are only filled in, never overwritten, unless ``overwrite`` is set.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Application, Company, Contact, ImportBatch
from app.services import email_utils as eu
from app.services import normalize as nz

MAX_ROWS_PER_SHEET = 5000
HEADER_SCAN_ROWS = 15

# normalised header -> field. Order matters only for readability.
COMPANY_COLUMNS: dict[str, str] = {
    "company": "name",
    "company name": "name",
    "organisation": "name",
    "organization": "name",
    "employer": "name",
    "company id": "ref",
    "website": "website",
    "company website": "website",
    "official website": "website",
    "careers page": "careers_url",
    "careers url": "careers_url",
    "careers link": "careers_url",
    "career page": "careers_url",
    "careers": "careers_url",
    "linkedin url": "linkedin_url",
    "company linkedin": "linkedin_url",
    "linkedin": "linkedin_url",
    "city": "city",
    "location": "city",
    "location mode": "city",
    "indian offices": "city",
    "offices": "city",
    "headquarters country": "country",
    "country": "country",
    "company type": "company_type",
    "company category": "company_type",
    "category": "company_type",
    "type": "company_type",
    "industry": "industry",
    "sector": "industry",
    "company size": "company_size",
    "size": "company_size",
    "employees": "company_size",
    "founded year": "founded_year",
    "founded": "founded_year",
    "hiring status": "hiring_status",
    "relevant roles": "roles_of_interest",
    "roles": "roles_of_interest",
    "job roles": "roles_of_interest",
    "required skills": "required_skills",
    "technology stack": "required_skills",
    "tech stack": "required_skills",
    "tech tags": "required_skills",
    "skills": "required_skills",
    "fresher eligible": "fresher_info",
    "graduate hiring": "fresher_info",
    "remote policy": "remote_policy",
    "india hiring eligibility": "india_eligibility",
    "india eligibility": "india_eligibility",
    "fit priority": "fit_priority",
    "priority": "fit_priority",
    "product": "description",
    "description": "description",
    "about": "description",
    "source url": "source_url",
    "notes": "notes",
}
DETAIL_FIELDS = {
    "website",
    "careers_url",
    "linkedin_url",
    "city",
    "country",
    "company_type",
    "industry",
    "company_size",
    "founded_year",
    "required_skills",
    "roles_of_interest",
}
CONTACT_COLUMNS = {
    "contact name": "contact_name",
    "hr name": "contact_name",
    "recruiter": "contact_name",
    "contact recruiter": "contact_name",
    "designation": "contact_title",
    "official recruitment email": "email",
    "recruitment email": "email",
    "hr email": "email",
    "email": "email",
    "contact email": "email",
    "linkedin profile": "contact_linkedin",
    "official contact page": "contact_page",
    "contact source url": "contact_source",
    "email verification status": "verification",
    "verification method": "verification_method",
}
VACANCY_COLUMNS = {
    "job title": "title",
    "role": "title",
    "position": "title",
    "direct application url": "apply_url",
    "application url": "apply_url",
    "apply link": "apply_url",
    "job link": "job_url",
    "job description url": "job_url",
    "job url": "job_url",
    "required technical skills": "skills",
    "experience requirements": "experience",
    "remote hybrid on site": "work_mode",
    "date posted": "posted",
    "application deadline": "deadline",
    "salary range": "salary",
    "department": "department",
    "date applied": "applied_on",
    "status": "status",
    "resume version": "resume",
    "follow up date auto 7d": "followup",
    "follow up date": "followup",
    "location mode": "location",
    "referral y n": "referral",
}
# Whole-value placeholders, and prefixes that only ever start a placeholder ("Not in source", "Not stated" ...).
PLACEHOLDER_VALUES = {"-", "—", "–", "?", "n/a", "na", "none", "nil", "null", "unknown", "tbd", "tba", "no data", "nan"}
PLACEHOLDER_PREFIXES = ("not ", "linkedin company search", "check posting", "see ats", "varies by")
URL_FIELDS = {
    "website",
    "careers_url",
    "linkedin_url",
    "source_url",
    "contact_linkedin",
    "contact_page",
    "contact_source",
    "job_url",
    "apply_url",
}
MODE_WORDS = re.compile(r"\b(hybrid|office|on-?site|remote-friendly|wfh|mode)\b", re.I)
CITY_ALIASES = {
    "bangalore": "bengaluru",
    "bengaluru": "bangalore",
    "bombay": "mumbai",
    "mumbai": "bombay",
    "gurgaon": "gurugram",
    "gurugram": "gurgaon",
    "madras": "chennai",
    "chennai": "madras",
    "calcutta": "kolkata",
    "kolkata": "calcutta",
    "poona": "pune",
    "trivandrum": "thiruvananthapuram",
}
APP_STATUS_MAP = {
    "applied": "Applied",
    "interview": "Interview",
    "assessment": "Assessment",
    "oa": "Assessment",
    "online assessment": "Assessment",
    "offer": "Offer",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
    "on hold": "On Hold",
    "to apply": "To Apply",
    "interested": "Interested",
    "saved": "Saved",
    "selected": "Selected",
}


class CompanyImportError(ValueError):
    pass


def norm_header(value: Any) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).split())


def clean(value: Any) -> str:
    """Cell -> text; placeholders ("Not in source", "—", "n/a" ...) -> ""."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = nz.collapse_ws(str(value))
    low = text.lower().strip(" .")
    if not low or low in PLACEHOLDER_VALUES or low.startswith(PLACEHOLDER_PREFIXES):
        return ""
    return text


def clean_url(value: Any) -> str:
    text = clean(value)
    return text[:1500] if nz.is_http_url(text) else ""


def city_terms(q: str) -> list[str]:
    """Search terms for a city, including its other common spelling (Bangalore <-> Bengaluru)."""
    q = q.strip().lower()
    return [t for t in dict.fromkeys([q, CITY_ALIASES.get(q, "")]) if t]


@dataclass
class SheetPlan:
    name: str
    kind: str  # companies|contacts|vacancies|applications|skipped
    header_row: int = 0
    columns: dict[int, str] = field(default_factory=dict)  # column index -> field
    unmapped: dict[int, str] = field(default_factory=dict)  # column index -> original header (kept in Company.extra)
    reason: str = ""


@dataclass
class SheetStats:
    sheet: str
    kind: str
    rows: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    reason: str = ""
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in ("sheet", "kind", "rows", "created", "updated", "unchanged", "skipped", "reason", "errors")}


@dataclass
class ImportResult:
    filename: str
    sheets: list[SheetStats]
    dry_run: bool

    def total(self, key: str) -> int:
        return sum(getattr(s, key) for s in self.sheets if s.kind != "skipped")

    def as_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "dry_run": self.dry_run,
            "sheets": [s.as_dict() for s in self.sheets],
            "totals": {k: self.total(k) for k in ("rows", "created", "updated", "unchanged", "skipped")},
        }


def plan_sheet(name: str, rows: list[tuple[Any, ...]]) -> SheetPlan:
    best: tuple[int, int, dict[int, str]] = (0, 0, {})
    for r_idx, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        mapped: dict[int, str] = {}
        for c_idx, cell in enumerate(row):
            h = norm_header(cell)
            fld = COMPANY_COLUMNS.get(h) or CONTACT_COLUMNS.get(h) or VACANCY_COLUMNS.get(h)
            if fld and fld not in mapped.values():
                mapped[c_idx] = fld
        if len(mapped) > len(best[2]):
            best = (r_idx, len(mapped), mapped)
    header_row, _, cols = best
    fields = set(cols.values())
    plan = SheetPlan(name=name, kind="skipped", header_row=header_row, columns=cols)
    if "name" not in fields:
        plan.reason = "no company column"
        return plan
    header = rows[header_row]
    plan.unmapped = {i: str(h) for i, h in enumerate(header) if h is not None and str(h).strip() and i not in cols}
    if "title" in fields and ({"applied_on", "status"} & fields):
        plan.kind = "applications"  # your own tracker (it may also have a recruiter column)
    elif "title" in fields and ("apply_url" in fields or "job_url" in fields):
        plan.kind = "vacancies"
    elif "email" in fields or "contact_name" in fields:
        plan.kind = "contacts"
    elif len(fields & DETAIL_FIELDS) >= 2:
        plan.kind = "companies"
    else:
        plan.reason = "only a company name; not enough company details to import"
    return plan


class _Importer:
    def __init__(self, db: Session, filename: str, overwrite: bool) -> None:
        self.db = db
        self.filename = filename
        self.overwrite = overwrite
        self.by_ref: dict[str, Company] = {}  # this file's own company IDs ("C001")
        self.touched: set[int] = set()

    # ------------------------------------------------------------ companies

    def _find(self, name: str, domain: str | None) -> Company | None:
        if domain:
            c = self.db.scalar(select(Company).where(Company.domain == domain))
            if c is not None:
                return c
        key = nz.norm_company(name)
        return self.db.scalar(select(Company).where(Company.norm_name == key).order_by(Company.id)) if key else None

    def _set(self, c: Company, attr: str, value: Any) -> bool:
        if value in ("", None):
            return False
        current = getattr(c, attr)
        if current == value or (current not in ("", None) and not self.overwrite):
            return False
        setattr(c, attr, value)
        return True

    def company_from_row(self, values: dict[str, str], extra: dict[str, str], ref_key: str) -> tuple[Company | None, str]:
        """Create or update one company. Returns (company, "created"|"updated"|"unchanged"|error text)."""
        name = values.get("name", "")[:200]
        if not name:
            return None, "no company name"
        website = values.get("website", "")
        domain = None
        if website:
            from app.services.company_research import ResearchError, normalize_domain

            try:
                domain = normalize_domain(website)
            except ResearchError:
                domain = None
        c = self.by_ref.get(ref_key) if ref_key else None
        c = c or self._find(name, domain)
        outcome = "updated"
        if c is None:
            if domain and self.db.scalar(select(Company.id).where(Company.domain == domain)):
                domain = None
            c = Company(name=name, norm_name=nz.norm_company(name), domain=domain, status="Researching", research_status="not_started")
            self.db.add(c)
            self.db.flush()
            outcome = "created"
        if ref_key:
            self.by_ref[ref_key] = c
        changed = False
        if domain and c.domain is None and not self.db.scalar(select(Company.id).where(Company.domain == domain, Company.id != c.id)):
            c.domain, changed = domain, True
        changed |= self._set(c, "website_url", website[:500])
        changed |= self._set(c, "careers_url", values.get("careers_url", ""))
        changed |= self._set(c, "linkedin_url", values.get("linkedin_url", "")[:500])
        for attr, limit in (
            ("country", 100),
            ("company_type", 100),
            ("industry", 200),
            ("company_size", 100),
            ("hiring_status", 200),
            ("fit_priority", 20),
            ("fresher_info", 300),
            ("remote_policy", 300),
            ("india_eligibility", 200),
        ):
            changed |= self._set(c, attr, values.get(attr, "")[:limit])
        for attr in ("roles_of_interest", "required_skills", "description"):
            changed |= self._set(c, attr, values.get(attr, "")[:5000])
        year = values.get("founded_year", "")
        if year.isdigit() and 1800 <= int(year) <= 2100:
            changed |= self._set(c, "founded_year", int(year))
        # City: union of every location mentioned (HQ city, Indian offices, "Bengaluru, hybrid").
        places = []
        for p in re.split(r"[;,/|]", values.get("city", "")):
            p = re.sub(r"^[^:]{0,30}:\s*", "", p.strip())  # "Offices listed: London" -> "London"
            p = re.sub(r"\s+(and|&)\s+others?$|\s+etc\.?$", "", p, flags=re.I).strip()
            if p and not MODE_WORDS.search(p) and len(p) <= 60:
                places.append(p)
        if places:
            have = [p.strip() for p in c.city.split(";") if p.strip()]
            merged = list(dict.fromkeys(have + places))
            if merged != have:
                c.city, changed = "; ".join(merged)[:300], True
        mode_text = values.get("city", "")
        if MODE_WORDS.search(mode_text) and not c.remote_policy:
            c.remote_policy, changed = mode_text[:300], True
        if values.get("notes") and values["notes"] not in c.notes:
            c.notes, changed = (c.notes + ("\n" if c.notes else "") + values["notes"])[:5000], True
        if values.get("source_url"):
            sources = dict(c.research_sources or {})
            if sources.get("directory") != values["source_url"]:
                sources["directory"] = values["source_url"]
                c.research_sources, changed = sources, True
        if extra:
            merged_extra = dict(c.extra or {})
            for k, v in extra.items():
                if v and (self.overwrite or k not in merged_extra):
                    merged_extra[k[:120]] = v[:500]
            if merged_extra != (c.extra or {}):
                c.extra, changed = merged_extra, True
        ref = f"{self.filename}#{ref_key.split('#')[-1] if ref_key else name}"
        if ref not in (c.import_refs or []):
            c.import_refs = [*(c.import_refs or []), ref][-20:]
        if outcome == "updated" and not changed:
            outcome = "unchanged"
        self.touched.add(c.id)
        return c, outcome

    # ------------------------------------------------------------ other sheet kinds

    def contact_from_row(self, values: dict[str, str], ref_key: str, batch: ImportBatch | None) -> str:
        company, outcome = self.company_from_row({"name": values.get("name", "")}, {}, ref_key)
        if company is None:
            return outcome
        email = eu.normalize_email(values.get("email", ""))
        if email and not eu.is_valid_email_syntax(email):
            return f"invalid email '{values.get('email', '')[:60]}'"
        name = values.get("contact_name", "")[:200]
        linkedin = values.get("contact_linkedin", "")
        if linkedin and "linkedin.com" not in linkedin.lower():
            linkedin = ""
        if not email and not linkedin:
            return "no email or LinkedIn profile"
        existing = self.db.scalar(select(Contact).where(Contact.email == email)) if email else None
        if existing is None and linkedin:
            existing = self.db.scalar(select(Contact).where(Contact.linkedin_url == linkedin))
        if existing is not None:
            changed = False
            for attr, val in (("name", name), ("title", values.get("contact_title", "")[:200]), ("linkedin_url", linkedin)):
                if val and not getattr(existing, attr):
                    setattr(existing, attr, val)
                    changed = True
            if existing.company_id is None:
                existing.company_id, changed = company.id, True
            return "updated" if changed else "unchanged"
        note = "; ".join(x for x in (values.get("verification", ""), values.get("verification_method", "")) if x)
        source = values.get("contact_page") or values.get("contact_source") or ""
        self.db.add(
            Contact(
                email=email or None,
                name=name,
                title=values.get("contact_title", "")[:200],
                company=company.name,
                company_id=company.id,
                linkedin_url=linkedin[:500],
                source_type="import",
                source_url=source[:1500],
                # Never marked verified by an import: you confirm provenance on the contact page before emailing.
                verified=False,
                notes=(f"Imported from {self.filename}. " + (f"File says: {note}" if note else ""))[:2000],
                import_batch_id=batch.id if batch else None,
            )
        )
        self.db.flush()
        return "created"

    def vacancy_from_row(self, values: dict[str, str], ref_key: str) -> str:
        from app.services.common import get_profile
        from app.services.discovery import upsert_job
        from app.services.scoring import Preferences
        from app.sources.base import RawJob, parse_iso

        company, outcome = self.company_from_row({"name": values.get("name", "")}, {}, ref_key)
        if company is None:
            return outcome
        url = values.get("apply_url") or values.get("job_url") or ""
        title = values.get("title", "")
        if not url or not title:
            return "missing job title or link"
        raw = RawJob(
            external_id=url,
            title=title[:300],
            company=company.name,
            job_url=values.get("job_url") or url,
            apply_url=url,
            description=" ".join(x for x in (values.get("skills", ""), values.get("experience", "")) if x),
            experience_text=values.get("experience", "")[:300],
            posted_at=parse_iso(values.get("posted", "")),
            closes_at=parse_iso(values.get("deadline", "")),
            salary=values.get("salary", "")[:200],
            listing_url=f"import:{self.filename}",
        )
        result = upsert_job(
            self.db, raw, Preferences.from_profile(get_profile(self.db)), None, utcnow(), origin="import", keep_filtered=True
        )
        if result.job is None:
            return result.outcome or "not stored"
        if result.job.company_id is None:
            result.job.company_id = company.id
        return "created" if result.outcome == "new" else "unchanged"

    def application_from_row(self, values: dict[str, str], ref_key: str) -> str:
        from app.services.common import add_event

        company, outcome = self.company_from_row({"name": values.get("name", "")}, {}, ref_key)
        if company is None:
            return outcome
        title = values.get("title", "")[:300]
        if not title:
            return "no role"
        dup = find_duplicate_application(self.db, company.name, title, company.id)
        if dup is not None:
            return "unchanged"
        stage = APP_STATUS_MAP.get(values.get("status", "").strip().lower(), "")
        applied: date | None = None
        try:
            applied = date.fromisoformat(values.get("applied_on", "")[:10]) if values.get("applied_on") else None
        except ValueError:
            return f"invalid date applied '{values.get('applied_on')}'"
        app = Application(
            company=company.name,
            company_id=company.id,
            job_title=title,
            job_url=(values.get("job_url") or values.get("apply_url") or "")[:1500],
            portal_applied_at=applied,
            stage=stage or ("Applied" if applied else "Interested"),
            notes=f"Imported from {self.filename}",
        )
        self.db.add(app)
        self.db.flush()
        add_event(self.db, app, "created", f"Imported from {self.filename}")
        return "created"


def find_duplicate_application(db: Session, company: str, title: str, company_id: int | None = None) -> Application | None:
    """Same company (by id or normalised name) and same normalised job title = the same application."""
    t = nz.norm_title(title)
    if not t:
        return None
    key = nz.norm_company(company)
    cands = db.scalars(select(Application).where(Application.stage != "Withdrawn")).all()
    for a in cands:
        same_company = (company_id is not None and a.company_id == company_id) or nz.norm_company(a.company) == key
        if same_company and nz.norm_title(a.job_title) == t:
            return a
    return None


def import_workbook(
    db: Session, data: bytes, filename: str, *, dry_run: bool = False, overwrite: bool = False, batch: ImportBatch | None = None
) -> ImportResult:
    """Import every recognisable sheet. With ``dry_run`` all changes are rolled back (statistics only)."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - openpyxl raises many types for bad files
        raise CompanyImportError(f"Could not read {filename} as an Excel workbook ({exc.__class__.__name__}).") from exc
    if db.get_bind().dialect.name == "sqlite":
        # pysqlite only opens a transaction before a data-changing statement, so a SAVEPOINT issued first would
        # become the transaction itself and commit on release (a dry run would keep rows). Open it explicitly.
        db.execute(text("DELETE FROM sync_ops WHERE 1 = 0"))
    imp = _Importer(db, filename, overwrite)
    sheets: list[SheetStats] = []
    order = {"companies": 0, "applications": 1, "vacancies": 2, "contacts": 3}
    plans = []
    for ws in wb.worksheets:
        rows = [r for r in ws.iter_rows(values_only=True)][: MAX_ROWS_PER_SHEET + HEADER_SCAN_ROWS]
        plans.append((plan_sheet(ws.title, rows), rows))
    # Company sheets first, so contacts/vacancies attach to fully described companies.
    plans.sort(key=lambda p: order.get(p[0].kind, 9))
    for plan, rows in plans:
        st = SheetStats(sheet=plan.name, kind=plan.kind, reason=plan.reason)
        sheets.append(st)
        if plan.kind == "skipped":
            continue
        for r_offset, row in enumerate(rows[plan.header_row + 1 :], start=plan.header_row + 2):
            if not any(c not in (None, "") for c in row):
                continue
            values: dict[str, str] = {}
            for idx, fld in plan.columns.items():
                cell = row[idx] if idx < len(row) else None
                v = clean_url(cell) if fld in URL_FIELDS else clean(cell)
                if fld in URL_FIELDS and not v and clean(cell) and fld in ("website", "careers_url"):
                    v = ""  # text in a link column (e.g. "see ATS board") is not a link; not stored
                values[fld] = v
            if not values.get("name"):
                continue  # numbered-but-empty tracker rows
            st.rows += 1
            ref_key = f"{filename}#{values['ref']}" if values.get("ref") else ""
            try:
                with db.begin_nested():
                    if plan.kind == "companies":
                        extra = {}
                        for idx, header in plan.unmapped.items():
                            v = clean(row[idx] if idx < len(row) else None)
                            if v:
                                extra[f"{plan.name}: {header}"] = v
                        _, outcome = imp.company_from_row(values, extra, ref_key)
                    elif plan.kind == "contacts":
                        outcome = imp.contact_from_row(values, ref_key, batch)
                    elif plan.kind == "vacancies":
                        outcome = imp.vacancy_from_row(values, ref_key)
                    else:
                        outcome = imp.application_from_row(values, ref_key)
            except Exception as exc:  # noqa: BLE001 - one bad row must not stop the import; it is reported
                outcome = f"error: {exc.__class__.__name__}: {str(exc)[:120]}"
            if outcome in ("created", "updated", "unchanged"):
                setattr(st, outcome, getattr(st, outcome) + 1)
            else:
                st.skipped += 1
                if len(st.errors) < 50:
                    st.errors.append(f"Row {r_offset}: {outcome}")
    wb.close()
    result = ImportResult(filename=filename, sheets=sheets, dry_run=dry_run)
    if dry_run:
        db.rollback()
    else:
        db.flush()
    return result
