"""SQLAlchemy 2 models.

Conventions: datetimes are naive UTC (see ``app.db.utcnow``); status values are
plain strings validated against the constants below so that SQLite and
PostgreSQL behave identically.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, utcnow

# ---------------------------------------------------------------- constants

JOB_STATUSES = ("New", "Reviewed", "Saved", "Applied", "Not Relevant", "Expired", "Duplicate")
EMAIL_STATUSES = (
    "None",
    "Draft",
    "Queued",
    "Sent",
    "Bounce Detected",
    "Reply Received",
    "Follow-up Due",
    "Follow-up Sent",
    "Closed",
)
FOLLOWUP_STATUSES = ("none", "due", "drafted", "sent", "no_followup", "replied", "closed")
DRAFT_STATUSES = ("draft", "sending", "sent", "failed", "unknown", "gmail_draft", "cancelled")
SEND_MODES = ("draft_only", "test_self", "live")
TEMPLATE_KINDS = ("application", "internship", "referral", "followup")
INBOUND_CLASSES = ("reply", "auto_reply", "hard_bounce", "soft_bounce", "opt_out", "unrelated")
WORK_MODES = ("remote", "hybrid", "onsite")
EXPERIENCE_LEVELS = ("fresher", "entry-level", "internship", "0-2 years")

DEFAULT_TARGET_ROLES = [
    "software developer",
    "python developer",
    "backend developer",
    "frontend developer",
    "full-stack developer",
    "web developer",
    "qa/automation",
    "devops/cloud",
    "cybersecurity",
]


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


# ---------------------------------------------------------------- auth


class User(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    session_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)


# ---------------------------------------------------------------- profile


class UserProfile(Base, TimestampMixin):
    """Single-row table holding the candidate profile, preferences and sending settings."""

    __tablename__ = "user_profile"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    contact_email: Mapped[str] = mapped_column(String(254), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    portfolio_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    github_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    linkedin_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    education: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    graduation_year: Mapped[int | None] = mapped_column(Integer)
    target_roles: Mapped[list[str]] = mapped_column(JSON, default=lambda: list(DEFAULT_TARGET_ROLES))
    experience_levels: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["fresher", "entry-level", "0-2 years"])
    max_experience_years: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    preferred_locations: Mapped[list[str]] = mapped_column(JSON, default=list)
    country: Mapped[str] = mapped_column(String(80), default="India", nullable=False)
    allow_international_remote: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    work_modes: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["remote", "hybrid", "onsite"])
    skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    include_keywords: Mapped[list[str]] = mapped_column(JSON, default=list)
    exclude_keywords: Mapped[list[str]] = mapped_column(JSON, default=list)
    daily_lead_target_min: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    daily_lead_target_max: Mapped[int] = mapped_column(Integer, default=40, nullable=False)
    daily_send_cap: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    recontact_cooldown_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    max_followups_per_application: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    followup_default_days: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    send_mode: Mapped[str] = mapped_column(String(20), default="draft_only", nullable=False)
    include_opt_out_line: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    __table_args__ = (
        CheckConstraint("followup_default_days BETWEEN 1 AND 7", name="ck_profile_followup_days"),
        CheckConstraint("daily_send_cap BETWEEN 1 AND 50", name="ck_profile_send_cap"),
    )


# ---------------------------------------------------------------- sources & jobs


class JobSource(Base, TimestampMixin):
    __tablename__ = "job_sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    adapter_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pause_reason: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    rate_limit_seconds: Mapped[float] = mapped_column(default=2.0, nullable=False)
    timeout_seconds: Mapped[float] = mapped_column(default=20.0, nullable=False)
    terms_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    robots_policy: Mapped[str] = mapped_column(String(30), default="unknown", nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_found_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    running_since: Mapped[datetime | None] = mapped_column(DateTime)

    jobs: Mapped[list[JobPosting]] = relationship(back_populates="source")
    runs: Mapped[list[SourceRun]] = relationship(back_populates="source", cascade="all, delete-orphan")

    __table_args__ = (UniqueConstraint("adapter_type", "source_url", name="uq_source_adapter_url"),)


class SourceRun(Base):
    __tablename__ = "source_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("job_sources.id", ondelete="CASCADE"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20), default="running", nullable=False)
    trigger: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)
    fetched: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicates: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    filtered: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expired: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    filter_reasons: Mapped[dict[str, int]] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)

    source: Mapped[JobSource] = relationship(back_populates="runs")


class JobPosting(Base, TimestampMixin):
    __tablename__ = "job_postings"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("job_sources.id", ondelete="SET NULL"), index=True)
    external_id: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    company: Mapped[str] = mapped_column(String(200), nullable=False)
    location: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    country: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    work_mode: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    experience_text: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    experience_min_years: Mapped[float | None] = mapped_column()
    fresher_eligible: Mapped[bool | None] = mapped_column(Boolean)
    skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime)
    closes_at: Mapped[datetime | None] = mapped_column(DateTime)
    salary: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    job_url: Mapped[str] = mapped_column(String(1500), nullable=False)
    canonical_url: Mapped[str] = mapped_column(String(1500), nullable=False, unique=True)
    apply_url: Mapped[str] = mapped_column(String(1500), default="", nullable=False)
    source_listing_url: Mapped[str] = mapped_column(String(1500), default="", nullable=False)
    source_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    recruitment_email: Mapped[str] = mapped_column(String(254), default="", nullable=False)
    recruitment_email_source_url: Mapped[str] = mapped_column(String(1500), default="", nullable=False)
    recruitment_email_found_at: Mapped[datetime | None] = mapped_column(DateTime)
    norm_title: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    norm_company: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    norm_location: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="New", nullable=False, index=True)
    relevance_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False, index=True)
    relevance_reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("job_postings.id", ondelete="SET NULL"))
    origin: Mapped[str] = mapped_column(String(20), default="source", nullable=False)  # source|manual|import|demo
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    source: Mapped[JobSource | None] = relationship(back_populates="jobs")
    applications: Mapped[list[Application]] = relationship(back_populates="job")

    __table_args__ = (Index("ix_job_first_seen", "first_seen_at"),)


# ---------------------------------------------------------------- contacts


class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # contacts|jobs
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    stored_name: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="preview", nullable=False)
    total_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    imported: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicates: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    invalid: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mapping: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    errors: Mapped[list[str]] = mapped_column(JSON, default=list)


class Contact(Base, TimestampMixin):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False, unique=True)
    company: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)
    source_url: Mapped[str] = mapped_column(String(1500), default="", nullable=False)
    discovered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    verified_note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    do_not_contact: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    dnc_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    hard_bounced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    invalid: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mx_status: Mapped[str] = mapped_column(String(20), default="unchecked", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    import_batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id", ondelete="SET NULL"))


# ---------------------------------------------------------------- resumes


class Resume(Base, TimestampMixin):
    __tablename__ = "resumes"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(300), nullable=False)
    attachment_filename: Mapped[str] = mapped_column(String(120), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    role_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    extracted_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    parsed: Mapped[list[ResumeSkill]] = relationship(back_populates="resume", cascade="all, delete-orphan")


class ResumeSkill(Base):
    """Parsed resume data: one row per skill / technology / project / experience keyword."""

    __tablename__ = "resume_skills"
    id: Mapped[int] = mapped_column(primary_key=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resumes.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(20), nullable=False)  # skill|project|experience
    value: Mapped[str] = mapped_column(String(300), nullable=False)
    occurrences: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    resume: Mapped[Resume] = relationship(back_populates="parsed")
    __table_args__ = (UniqueConstraint("resume_id", "category", "value", name="uq_resume_skill"),)


# ---------------------------------------------------------------- applications


class Application(Base, TimestampMixin):
    __tablename__ = "applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("job_postings.id", ondelete="SET NULL"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), index=True)
    resume_id: Mapped[int | None] = mapped_column(ForeignKey("resumes.id", ondelete="SET NULL"))
    company: Mapped[str] = mapped_column(String(200), nullable=False)
    job_title: Mapped[str] = mapped_column(String(300), nullable=False)
    portal_applied_at: Mapped[date | None] = mapped_column(Date)
    portal_reference: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    next_followup_on: Mapped[date | None] = mapped_column(Date)
    email_status: Mapped[str] = mapped_column(String(30), default="None", nullable=False, index=True)
    followup_status: Mapped[str] = mapped_column(String(20), default="none", nullable=False)
    gmail_thread_id: Mapped[str] = mapped_column(String(100), default="", nullable=False, index=True)
    original_message_id: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    original_subject: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime)
    bounced_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)

    job: Mapped[JobPosting | None] = relationship(back_populates="applications")
    contact: Mapped[Contact | None] = relationship()
    resume: Mapped[Resume | None] = relationship()
    events: Mapped[list[ApplicationEvent]] = relationship(
        back_populates="application", cascade="all, delete-orphan", order_by="ApplicationEvent.at"
    )
    followups: Mapped[list[FollowUp]] = relationship(back_populates="application", cascade="all, delete-orphan")


class ApplicationEvent(Base):
    """Timeline entries: discovered, reviewed, applied, drafted, approved, sent, bounce, reply, follow-up."""

    __tablename__ = "application_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)

    application: Mapped[Application] = relationship(back_populates="events")


# ---------------------------------------------------------------- email


class EmailTemplate(Base, TimestampMixin):
    __tablename__ = "email_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class EmailDraft(Base, TimestampMixin):
    __tablename__ = "email_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="RESTRICT"), index=True)
    template_id: Mapped[int | None] = mapped_column(ForeignKey("email_templates.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(20), default="initial", nullable=False)  # initial|followup
    to_email: Mapped[str] = mapped_column(String(254), nullable=False)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    resume_id: Mapped[int | None] = mapped_column(ForeignKey("resumes.id", ondelete="SET NULL"))
    attach_resume: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    resume_choice_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    resume_recommendation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    render_warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    rfc822_message_id: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    in_reply_to: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    thread_id: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    test_sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    gmail_message_id: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    gmail_draft_id: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)

    application: Mapped[Application] = relationship()
    contact: Mapped[Contact] = relationship()
    resume: Mapped[Resume | None] = relationship()
    template: Mapped[EmailTemplate | None] = relationship()
    revisions: Mapped[list[EmailDraftRevision]] = relationship(
        back_populates="draft", cascade="all, delete-orphan", order_by="EmailDraftRevision.created_at"
    )


class EmailDraftRevision(Base):
    __tablename__ = "email_draft_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("email_drafts.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    resume_id: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(60), default="edit", nullable=False)

    draft: Mapped[EmailDraft] = relationship(back_populates="revisions")


class EmailSendEvent(Base):
    __tablename__ = "email_send_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("email_drafts.id", ondelete="CASCADE"), index=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)  # live|test_self|draft_only
    status: Mapped[str] = mapped_column(String(30), nullable=False)  # accepted|failed|unknown|gmail_draft|test_accepted
    to_email: Mapped[str] = mapped_column(String(254), nullable=False)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    attachment_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    attachment_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attachment_sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    rfc822_message_id: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    gmail_message_id: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    gmail_thread_id: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    api_status_code: Mapped[int | None] = mapped_column(Integer)
    api_result: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)


class FollowUp(Base, TimestampMixin):
    __tablename__ = "followups"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    interval_days: Mapped[int] = mapped_column(Integer, nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="due", nullable=False)  # due|drafted|sent|skipped
    draft_id: Mapped[int | None] = mapped_column(ForeignKey("email_drafts.id", ondelete="SET NULL"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)

    application: Mapped[Application] = relationship(back_populates="followups")
    __table_args__ = (
        UniqueConstraint("application_id", "interval_days", name="uq_followup_app_interval"),
        CheckConstraint("interval_days BETWEEN 1 AND 7", name="ck_followup_interval"),
    )


class InboundMessage(Base):
    __tablename__ = "inbound_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    gmail_message_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    gmail_thread_id: Mapped[str] = mapped_column(String(100), default="", nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), index=True)
    from_address: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    subject: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    snippet: Mapped[str] = mapped_column(Text, default="", nullable=False)
    received_at: Mapped[datetime | None] = mapped_column(DateTime)
    classification: Mapped[str] = mapped_column(String(20), nullable=False)
    classification_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    manually_corrected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class GmailSyncState(Base, TimestampMixin):
    """Single row: Gmail connection (encrypted tokens) and sync cursor."""

    __tablename__ = "gmail_sync_state"
    id: Mapped[int] = mapped_column(primary_key=True)
    email_address: Mapped[str] = mapped_column(String(254), default="", nullable=False)
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="", nullable=False)
    access_token_enc: Mapped[str] = mapped_column(Text, default="", nullable=False)
    access_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    scopes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime)
    history_id: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_sync_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_full_sync_at: Mapped[datetime | None] = mapped_column(DateTime)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(80), default="system", nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    entity_id: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
