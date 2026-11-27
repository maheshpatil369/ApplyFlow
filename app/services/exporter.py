"""CSV / XLSX export with spreadsheet formula-injection protection."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Application, Contact, JobPosting

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(v) for v in value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return value
    s = str(value)
    if s.startswith(FORMULA_PREFIXES):
        return "'" + s
    return s


def dataset(db: Session, name: str) -> tuple[list[str], list[list[Any]]]:
    rows: list[list[Any]]
    if name == "jobs":
        headers = [
            "id",
            "title",
            "company",
            "location",
            "work_mode",
            "experience",
            "fresher_eligible",
            "skills",
            "status",
            "relevance_score",
            "posted_at",
            "closes_at",
            "salary",
            "job_url",
            "source",
            "recruitment_email",
            "recruitment_email_source",
            "first_seen_at",
            "last_checked_at",
        ]
        rows = [
            [
                j.id,
                j.title,
                j.company,
                j.location or "Not listed",
                j.work_mode or "Not listed",
                j.experience_text or "Not listed",
                j.fresher_eligible,
                j.skills,
                j.status,
                j.relevance_score,
                j.posted_at,
                j.closes_at,
                j.salary or "Not listed",
                j.job_url,
                j.source_name,
                j.recruitment_email,
                j.recruitment_email_source_url,
                j.first_seen_at,
                j.last_checked_at,
            ]
            for j in db.scalars(select(JobPosting).order_by(JobPosting.first_seen_at.desc())).all()
        ]
    elif name == "contacts":
        headers = [
            "id",
            "name",
            "email",
            "company",
            "title",
            "source_type",
            "source_url",
            "verified",
            "do_not_contact",
            "dnc_reason",
            "hard_bounced",
            "invalid",
            "discovered_at",
            "notes",
        ]
        rows = [
            [
                c.id,
                c.name,
                c.email,
                c.company,
                c.title,
                c.source_type,
                c.source_url,
                c.verified,
                c.do_not_contact,
                c.dnc_reason,
                c.hard_bounced,
                c.invalid,
                c.discovered_at,
                c.notes,
            ]
            for c in db.scalars(select(Contact).order_by(Contact.id)).all()
        ]
    elif name == "applications":
        headers = [
            "id",
            "company",
            "job_title",
            "portal_applied_at",
            "portal_reference",
            "email_status",
            "followup_status",
            "recipient",
            "resume",
            "sent_at",
            "replied_at",
            "bounced_at",
            "next_followup_on",
            "notes",
        ]
        rows = [
            [
                a.id,
                a.company,
                a.job_title,
                a.portal_applied_at,
                a.portal_reference,
                a.email_status,
                a.followup_status,
                a.contact.email if a.contact else "",
                a.resume.label if a.resume else "",
                a.sent_at,
                a.replied_at,
                a.bounced_at,
                a.next_followup_on,
                a.notes,
            ]
            for a in db.scalars(select(Application).order_by(Application.id)).all()
        ]
    elif name == "analytics":
        from app.services.analytics import summary

        s = summary(db)
        headers = ["metric", "value", "definition"]
        rows = [[m["label"], m["value"], m["definition"]] for m in s["metrics"]]
    else:
        raise ValueError("Unknown export")
    return headers, rows


def to_csv(headers: list[str], rows: Iterable[list[Any]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    for r in rows:
        w.writerow([safe_cell(v) for v in r])
    return buf.getvalue().encode("utf-8-sig")


def to_xlsx(headers: list[str], rows: Iterable[list[Any]], title: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = title[:31]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for r in rows:
        ws.append([safe_cell(v) for v in r])
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
