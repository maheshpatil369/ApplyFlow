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
    LargeBinary,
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
TEMPLATE_KINDS = ("application", "internship", "referral", "followup", "outreach", "outreach_followup", "quick")
INBOUND_CLASSES = ("reply", "auto_reply", "hard_bounce", "soft_bounce", "opt_out", "unrelated")
WORK_MODES = ("remote", "hybrid", "onsite")
COMPANY_STATUSES = ("Researching", "Suitable", "Contacted", "Applied", "Replied", "Interview", "Rejected", "No response", "Closed")
CAMPAIGN_STATUSES = ("draft", "active", "paused", "completed", "stopped", "cancelled")
CAMPAIGN_SCHEDULES = ("once", "interval")
TARGET_STATUSES = ("pending", "active", "waiting", "paused", "completed", "stopped", "cancelled")
EXPERIENCE_LEVELS = ("fresher", "entry-level", "internship", "0-2 years")
APPLICATION_STAGES = (
    "Interested",
    "Saved",
    "To Apply",
    "Preparing Application",
    "Applied",
    "Assessment",
    "Interview",
    "Offer",
    "Selected",
    "Rejected",
    "On Hold",
    "Withdrawn",
)
REMINDER_KINDS = ("application", "deadline", "interview", "followup", "other")
CONTACT_STATUSES = (
    "Not Contacted",
    "Connection Requested",
    "Connected",
    "Message Sent",
    "Replied",
    "Referral Received",
    "No Response",
    "Do Not Contact",
)
MESSAGE_KINDS = ("connection", "referral", "cold", "hr_email", "followup", "alumni")
MESSAGE_STYLES = ("professional", "friendly", "short", "formal", "personalized")
INTERVIEW_STATUSES = ("scheduled", "completed", "cancelled")
QUESTION_CATEGORIES = ("technical", "hr", "project", "fresher", "company")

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
    # Campaign automation: off until the owner explicitly opts in; the emergency stop halts every automated send.
    automation_opt_in: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    automation_emergency_stop: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # "strict": ask you to choose when resume matching is unsure; "approve_all": always use the best match.
    resume_check_mode: Mapped[str] = mapped_column(String(20), default="strict", nullable=False)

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
    origin: Mapped[str] = mapped_column(String(20), default="source", nullable=False)  # source|manual|import|demo|research
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True)
    department: Mapped[str] = mapped_column(String(200), default="", nullable=False)

    source: Mapped[JobSource | None] = relationship(back_populates="jobs")
    applications: Mapped[list[Application]] = relationship(back_populates="job")

    __table_args__ = (Index("ix_job_first_seen", "first_seen_at"),)


# ---------------------------------------------------------------- contacts


class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # contacts|jobs|companies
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
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # company imports: per-sheet statistics


class Contact(Base, TimestampMixin):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    # Nullable: a contact found through a LinkedIn search may have no known email.
    email: Mapped[str | None] = mapped_column(String(254), nullable=True, unique=True)
    company: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    linkedin_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    relationship_status: Mapped[str] = mapped_column(String(30), default="Not Contacted", nullable=False, index=True)
    last_contacted_at: Mapped[datetime | None] = mapped_column(DateTime)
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
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True)

    jobs: Mapped[list[JobPosting]] = relationship(secondary="contact_jobs", order_by="JobPosting.id")


class ContactJob(Base):
    """Many-to-many: a contact can be relevant to several jobs (referrer, recruiter, hiring manager)."""

    __tablename__ = "contact_jobs"
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("job_postings.id", ondelete="CASCADE"), primary_key=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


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
    # Copy of the PDF in the database, so hosts without a persistent disk (e.g. Railway without a volume) never
    # lose it on redeploy. The file in APPLYFLOW_DATA_DIR/resumes is restored from it when missing.
    file_data: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)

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
    job_url: Mapped[str] = mapped_column(String(1500), default="", nullable=False)
    job_description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    deadline: Mapped[date | None] = mapped_column(Date, index=True)
    client_uuid: Mapped[str | None] = mapped_column(String(36), unique=True)  # created offline: id from the browser
    stage: Mapped[str] = mapped_column(String(30), default="Interested", nullable=False, index=True)
    application_method: Mapped[str] = mapped_column(String(40), default="", nullable=False)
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
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True)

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
    # Campaign automation: which scheduled thread this draft belongs to, its position in the sequence
    # (1 = initial email, 2+ = follow-ups) and the content hash the owner approved for automated sending.
    campaign_target_id: Mapped[int | None] = mapped_column(ForeignKey("campaign_targets.id", ondelete="SET NULL"), index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    approved_content_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    application: Mapped[Application] = relationship()
    contact: Mapped[Contact] = relationship()
    resume: Mapped[Resume | None] = relationship()
    template: Mapped[EmailTemplate | None] = relationship()
    campaign_target: Mapped[CampaignTarget | None] = relationship(back_populates="drafts", foreign_keys=[campaign_target_id])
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
    # Set when Google rejects the refresh token (expired / revoked); cleared on the next successful connect or refresh.
    auth_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    auth_error_at: Mapped[datetime | None] = mapped_column(DateTime)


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


# ---------------------------------------------------------------- companies & outreach


class Company(Base, TimestampMixin):
    """A company you research or contact. Research fields only hold data read from official pages."""

    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    norm_name: Mapped[str] = mapped_column(String(200), default="", nullable=False, index=True)
    domain: Mapped[str | None] = mapped_column(String(253), unique=True)
    website_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    careers_url: Mapped[str] = mapped_column(String(1500), default="", nullable=False)
    ats_type: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    ats_identifier: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    industry: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    products: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tech_focus: Mapped[list[str]] = mapped_column(JSON, default=list)
    company_size: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    research_status: Mapped[str] = mapped_column(String(20), default="not_started", nullable=False)
    research_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    research_sources: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    research_log: Mapped[list[str]] = mapped_column(JSON, default=list)
    researched_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20), default="Researching", nullable=False, index=True)
    additional_info: Mapped[str] = mapped_column(Text, default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("job_sources.id", ondelete="SET NULL"))
    # Directory fields (Excel imports or typed by you). Empty means "not known"; nothing is guessed.
    city: Mapped[str] = mapped_column(String(300), default="", nullable=False, index=True)
    country: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    company_type: Mapped[str] = mapped_column(String(100), default="", nullable=False, index=True)
    linkedin_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    founded_year: Mapped[int | None] = mapped_column(Integer)
    hiring_status: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    fit_priority: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    roles_of_interest: Mapped[str] = mapped_column(Text, default="", nullable=False)
    required_skills: Mapped[str] = mapped_column(Text, default="", nullable=False)
    fresher_info: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    remote_policy: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    india_eligibility: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    extra: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)  # other imported columns, "Sheet: Column" -> value
    import_refs: Mapped[list[str]] = mapped_column(JSON, default=list)  # "file#sheet#row-id" each import came from
    client_uuid: Mapped[str | None] = mapped_column(String(36), unique=True)  # created offline: id from the browser

    source: Mapped[JobSource | None] = relationship()


class OutreachCampaign(Base, TimestampMixin):
    """HR outreach for one company: positions x recipients, each with its own reviewed email sequence."""

    __tablename__ = "outreach_campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    schedule_kind: Mapped[str] = mapped_column(String(20), default="interval", nullable=False)
    interval_days: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    start_at: Mapped[datetime | None] = mapped_column(DateTime)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    max_per_day: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    automation_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pause_recipient_on_reply: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    custom_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    approved_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    approval_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime)
    paused_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    stop_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_run_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)

    company: Mapped[Company | None] = relationship()
    positions: Mapped[list[CampaignPosition]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan", order_by="CampaignPosition.sort_order"
    )
    targets: Mapped[list[CampaignTarget]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan", order_by="CampaignTarget.id"
    )

    __table_args__ = (
        CheckConstraint("interval_days BETWEEN 1 AND 7", name="ck_campaign_interval"),
        CheckConstraint("max_attempts BETWEEN 1 AND 10", name="ck_campaign_attempts"),
        CheckConstraint("max_per_day BETWEEN 1 AND 50", name="ck_campaign_per_day"),
    )


class CampaignPosition(Base):
    __tablename__ = "campaign_positions"
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("outreach_campaigns.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("job_postings.id", ondelete="SET NULL"))
    resume_id: Mapped[int | None] = mapped_column(ForeignKey("resumes.id", ondelete="SET NULL"))
    resume_choice_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    resume_recommendation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    match: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    campaign: Mapped[OutreachCampaign] = relationship(back_populates="positions")
    job: Mapped[JobPosting | None] = relationship()
    resume: Mapped[Resume | None] = relationship()
    __table_args__ = (UniqueConstraint("campaign_id", "title", name="uq_campaign_position_title"),)


class CampaignTarget(Base, TimestampMixin):
    """One conversation thread: a position sent to one recipient, with its own schedule."""

    __tablename__ = "campaign_targets"
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("outreach_campaigns.id", ondelete="CASCADE"), index=True)
    position_id: Mapped[int] = mapped_column(ForeignKey("campaign_positions.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="RESTRICT"), index=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    next_send_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    emails_sent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stop_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    retry_after: Mapped[datetime | None] = mapped_column(DateTime)

    campaign: Mapped[OutreachCampaign] = relationship(back_populates="targets")
    position: Mapped[CampaignPosition] = relationship()
    contact: Mapped[Contact] = relationship()
    application: Mapped[Application | None] = relationship()
    drafts: Mapped[list[EmailDraft]] = relationship(
        back_populates="campaign_target", order_by="EmailDraft.sequence", foreign_keys="EmailDraft.campaign_target_id"
    )
    __table_args__ = (UniqueConstraint("position_id", "contact_id", name="uq_target_position_contact"),)


class SchedulerLease(Base):
    """Database lease so that only one process runs a background job at a time (rolling deploys, extra workers)."""

    __tablename__ = "scheduler_leases"
    name: Mapped[str] = mapped_column(String(60), primary_key=True)
    owner: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AppRelease(Base):
    """One deployed build of ApplyFlow. A new row (next number) is recorded on the first start of each new
    deployment / commit / code version; restarts of the same build don't add rows."""

    __tablename__ = "app_releases"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    build_id: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    source: Mapped[str] = mapped_column(String(20), default="code", nullable=False)  # railway | git | env | code
    commit_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    commit_message: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    app_version: Mapped[str] = mapped_column(String(30), default="", nullable=False)
    deployed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)


# ---------------------------------------------------------------- outreach studio & interviews


class OutreachMessage(Base, TimestampMixin):
    """A LinkedIn message / email text written in the Message Studio. Never sent by ApplyFlow: the user copies
    it and sends it themselves. ``is_template`` rows are reusable starting points saved by the user."""

    __tablename__ = "outreach_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    style: Mapped[str] = mapped_column(String(20), default="professional", nullable=False)
    subject: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("job_postings.id", ondelete="SET NULL"), index=True)
    company: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    recipient_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    is_template: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    template_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    sent_marked_at: Mapped[datetime | None] = mapped_column(DateTime)  # the user says they sent it themselves

    contact: Mapped[Contact | None] = relationship()
    job: Mapped[JobPosting | None] = relationship()


class Interview(Base, TimestampMixin):
    __tablename__ = "interviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    round_name: Mapped[str] = mapped_column(String(120), default="Interview", nullable=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    mode: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="scheduled", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    checklist: Mapped[dict[str, bool]] = mapped_column(JSON, default=dict)

    application: Mapped[Application] = relationship()


class InterviewQuestion(Base, TimestampMixin):
    __tablename__ = "interview_questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, default="", nullable=False)
    origin: Mapped[str] = mapped_column(String(20), default="generated", nullable=False)  # generated|manual


# ---------------------------------------------------------------- reminders & offline sync


class Reminder(Base, TimestampMixin):
    """Your own reminder (apply by, prepare for, follow up with...). Interview dates, follow-up dates and application
    deadlines are shown alongside these; they are not copied into this table."""

    __tablename__ = "reminders"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="other", nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    done_at: Mapped[datetime | None] = mapped_column(DateTime)
    client_uuid: Mapped[str | None] = mapped_column(String(36), unique=True)

    application: Mapped[Application | None] = relationship()
    company: Mapped[Company | None] = relationship()


class SyncOp(Base):
    """One change queued by the offline app. The browser-generated ``op_id`` makes replays harmless: an op that was
    already applied returns its stored result instead of being applied twice."""

    __tablename__ = "sync_ops"
    op_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity: Mapped[str] = mapped_column(String(20), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_id: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # applied|merged|conflict|rejected
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


# ---------------------------------------------------------------- Auto Apply (browser extension)

ANSWER_CHOICES = ("yes", "no", "ask", "text")
AUTOFILL_STATUSES = ("draft", "ready_for_review", "submitted", "failed", "verification_required", "already_applied")


class AutoApplySettings(Base, TimestampMixin):
    """Application-form answers that UserProfile doesn't already hold (address, salary, notice period, work
    authorisation...). Name, email, phone, links, education, skills, locations and work modes stay in UserProfile:
    the Auto Apply page edits those same columns, so there is one source of truth. Single row (id=1)."""

    __tablename__ = "auto_apply_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    default_resume_id: Mapped[int | None] = mapped_column(ForeignKey("resumes.id", ondelete="SET NULL"))

    default_resume: Mapped[Resume | None] = relationship()


class AnswerRule(Base, TimestampMixin):
    """Your answer to a common application question ("Are you willing to relocate?"). ``ask`` means: never fill it,
    always ask you. ``patterns`` are extra phrasings the extension should recognise."""

    __tablename__ = "answer_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    question: Mapped[str] = mapped_column(String(300), nullable=False)
    patterns: Mapped[list[str]] = mapped_column(JSON, default=list)
    answer: Mapped[str] = mapped_column(String(10), default="ask", nullable=False)
    text_value: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ExtensionToken(Base):
    """A connection from the browser extension. Only a SHA-256 hash of the token is stored; the token itself is shown
    once when you create it. Revoking it (or logging out from the extension) disconnects that browser."""

    __tablename__ = "extension_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class AutofillRun(Base, TimestampMixin):
    """One application form the extension worked on. ``submitted`` is only recorded after the extension saw the
    site confirm the submission (``verified``); clicking the button alone is never enough."""

    __tablename__ = "autofill_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_run_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), index=True)
    resume_id: Mapped[int | None] = mapped_column(ForeignKey("resumes.id", ondelete="SET NULL"))
    url: Mapped[str] = mapped_column(String(1500), default="", nullable=False)
    site: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    company: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    job_title: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    filled_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    field_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    missing: Mapped[list[str]] = mapped_column(JSON, default=list)
    errors: Mapped[list[str]] = mapped_column(JSON, default=list)
    reference: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)

    application: Mapped[Application | None] = relationship()
    resume: Mapped[Resume | None] = relationship()
