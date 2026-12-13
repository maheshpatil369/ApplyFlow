"""Message Studio: personalised LinkedIn messages, referral requests and HR emails.

Rule-based and deterministic: every sentence is built only from facts the user has stored (profile, resume,
job, contact). When a fact is missing the sentence is left out; nothing is invented. "Regenerate" cycles through
wording variants. ApplyFlow never sends these messages: the user copies them and sends them personally.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MESSAGE_KINDS, MESSAGE_STYLES, Contact, JobPosting, Resume, ResumeSkill, UserProfile
from app.services.referrals import college_of

KIND_LABELS = {
    "connection": "LinkedIn connection request",
    "referral": "Referral request",
    "cold": "Cold LinkedIn message",
    "hr_email": "HR email",
    "followup": "Follow-up message",
    "alumni": "Alumni outreach",
}
STYLE_LABELS = {
    "professional": "Professional",
    "friendly": "Friendly",
    "short": "Short and direct",
    "formal": "Formal",
    "personalized": "Personalized",
}
CONNECTION_LIMIT = 300  # LinkedIn's limit for a connection note (free accounts may be limited to 200)


@dataclass
class Facts:
    name: str = ""
    college: str = ""
    degree: str = ""
    grad_year: int | None = None
    skills: list[str] = field(default_factory=list)
    project: str = ""
    job_title: str = ""
    company: str = ""
    job_url: str = ""
    recipient: str = ""
    recipient_title: str = ""
    portfolio: str = ""
    linkedin: str = ""

    @property
    def missing(self) -> list[str]:
        """Facts the message would use but that are not known; they are left out, never made up."""
        pairs = (("your name", self.name), ("company", self.company), ("job title", self.job_title), ("recipient name", self.recipient))
        return [label for label, value in pairs if not value]

    @property
    def first(self) -> str:
        return self.recipient.split()[0] if self.recipient else ""


@dataclass
class Generated:
    subject: str
    body: str
    missing: list[str]
    limit: int | None


def gather_facts(
    db: Session,
    profile: UserProfile,
    job: JobPosting | None = None,
    contact: Contact | None = None,
    resume: Resume | None = None,
    company: str = "",
    job_title: str = "",
    recipient: str = "",
    recipient_title: str = "",
) -> Facts:
    f = Facts(
        name=profile.full_name.strip(),
        college=college_of(profile),
        degree=(profile.education.split(",")[0].strip() if "," in (profile.education or "") else ""),
        grad_year=profile.graduation_year,
        portfolio=profile.portfolio_url or profile.github_url or "",
        linkedin=profile.linkedin_url or "",
        job_title=(job.title if job else "") or job_title.strip(),
        company=(job.company if job else "") or (contact.company if contact else "") or company.strip(),
        job_url=(job.apply_url or job.job_url) if job else "",
        recipient=(contact.name if contact else "") or recipient.strip(),
        recipient_title=(contact.title if contact else "") or recipient_title.strip(),
    )
    resume_skills: list[str] = []
    if resume is not None:
        rows = db.scalars(select(ResumeSkill).where(ResumeSkill.resume_id == resume.id).order_by(ResumeSkill.occurrences.desc())).all()
        resume_skills = [r.value for r in rows if r.category == "skill"]
        projects = [r.value for r in rows if r.category == "project"]
        f.project = projects[0] if projects else ""
    have = resume_skills or list(profile.skills or [])
    if job is not None and job.skills:
        lower = {s.lower() for s in have}
        matched = [s for s in job.skills if s.lower() in lower]
        f.skills = (matched or have)[:4]
    else:
        f.skills = have[:4]
    return f


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _pick(options: list[str], variant: int) -> str:
    return options[variant % len(options)]


def _greet(f: Facts, style: str, variant: int) -> str:
    if style == "formal":
        return f"Dear {f.recipient}," if f.recipient else "Dear Hiring Team,"
    if not f.first:
        return _pick(["Hi there,", "Hello,"], variant)
    return _pick([f"Hi {f.first},", f"Hello {f.first},"], variant)


def _intro(f: Facts, style: str, variant: int) -> str:
    """'I'm Asha, a 2025 B.Tech graduate from XYZ College' -- built only from known facts."""
    who = "I" if not f.name else (f"I'm {f.name}" if style != "formal" else f"My name is {f.name}")
    bits: list[str] = []
    if f.degree or f.college:
        grad = f"{f.grad_year} " if f.grad_year else ""
        deg = f"{grad}{f.degree} graduate" if f.degree else (f"{grad}graduate" if grad else "student")
        bits.append(f"{deg} from {f.college}" if f.college else deg)
    if who == "I":
        return f"I am a {bits[0]}" if bits else ""
    return who + (", a " + bits[0] if bits else "")


def _skills_line(f: Facts, variant: int) -> str:
    if not f.skills:
        return ""
    return _pick(
        [f"I work with {_join(f.skills)}", f"My experience includes {_join(f.skills)}", f"I've been building with {_join(f.skills)}"],
        variant,
    )


def _target(f: Facts) -> str:
    if f.job_title and f.company:
        return f"the {f.job_title} role at {f.company}"
    if f.company:
        return f"opportunities at {f.company}"
    if f.job_title:
        return f"the {f.job_title} role"
    return "opportunities on your team"


def _sign(f: Facts, style: str) -> str:
    close = {"formal": "Yours sincerely,", "friendly": "Thanks so much!", "short": "Thanks,"}.get(style, "Best regards,")
    lines = [close]
    if f.name:
        lines.append(f.name)
    if style in ("formal", "professional", "personalized") and (f.linkedin or f.portfolio):
        lines.append(f.linkedin or f.portfolio)
    return "\n".join(lines)


def _sentences(*parts: str) -> str:
    out = []
    for p in parts:
        p = (p or "").strip()
        if p:
            out.append(p if p.endswith(("?", "!", ".")) else p + ".")
    return " ".join(out)


def generate(kind: str, style: str, f: Facts, variant: int = 0) -> Generated:
    kind = kind if kind in MESSAGE_KINDS else "referral"
    style = style if style in MESSAGE_STYLES else "professional"
    v = max(0, variant)
    target = _target(f)
    intro = _intro(f, style, v)
    skills = _skills_line(f, v)
    project = f"Recently I built {f.project}" if f.project and style in ("personalized", "professional", "friendly") else ""
    link = f"Job link: {f.job_url}" if f.job_url else ""
    subject = ""
    limit = None

    if kind == "connection":
        limit = CONNECTION_LIMIT
        alumni = f"Fellow {f.college} alum here" if f.college and style in ("friendly", "personalized") else ""
        hello = f"Hi {f.first}," if f.first else "Hi,"
        options = [
            hello
            + " "
            + _sentences(
                intro, "" if f.college and f.college in intro else alumni, f"I'm interested in {target} and would love to connect"
            ),
            hello
            + " "
            + _sentences(
                alumni, f"I came across your profile while looking into {target}", "I'd be glad to connect and learn from your experience"
            ),
            hello + " " + _sentences(intro, f"I'm applying for {target} and would appreciate connecting"),
        ]
        if style == "short":
            options = [
                hello + " " + _sentences(f"I'm interested in {target}", "Would love to connect"),
                hello + " " + _sentences(f"I'm applying for {target}", "Happy to connect!"),
            ]
        body = _pick(options, v)
        # Keep within the limit by dropping optional sentences, never by cutting mid-word.
        for drop in (alumni, intro):
            if len(body) > limit and drop:
                body = body.replace(drop.rstrip(".") + ". ", "").replace(", " + drop, "")
        if len(body) > limit:
            body = hello + " " + _sentences(f"I'm interested in {target} and would love to connect")
        return Generated("", body, f.missing, limit)

    if kind == "referral":
        ask = _pick(
            [
                "If you think my profile is a fit, would you be open to referring me?",
                "Would you be comfortable referring me if my background looks relevant?",
                "I'd be grateful if you could consider referring me",
            ],
            v,
        )
        offer = "I'm happy to share my resume and anything else that makes it easier for you"
        if style == "short":
            body = "\n\n".join([_greet(f, style, v), _sentences(intro, f"I'm applying for {target}", ask), link, _sign(f, style)])
        else:
            body = "\n\n".join(
                x
                for x in [
                    _greet(f, style, v),
                    _sentences(intro, skills, project),
                    _sentences(f"I'm applying for {target}", ask, offer),
                    link,
                    _sign(f, style),
                ]
                if x
            )
        subject = f"Referral request: {f.job_title or 'role'} at {f.company}".strip() if f.company else "Referral request"

    elif kind == "cold":
        why = f"I noticed you work as {f.recipient_title} at {f.company}" if f.recipient_title and f.company else ""
        ask = _pick(
            [
                "Would you be open to a short chat about the team and what it looks for in candidates?",
                "I'd appreciate any advice on how to stand out for this role",
                "If you have a few minutes, I'd love to hear about your experience on the team",
            ],
            v,
        )
        parts = [
            _greet(f, style, v),
            _sentences(why, intro, f"I'm interested in {target}"),
            _sentences(skills, project) if style != "short" else "",
            _sentences(ask),
            _sign(f, style),
        ]
        body = "\n\n".join(x for x in parts if x)

    elif kind == "hr_email":
        subject = (
            f"Application for {f.job_title}" + (f" – {f.name}" if f.name else "")
            if f.job_title
            else ("Job application" + (f" – {f.name}" if f.name else ""))
        )
        opener = _pick(
            [
                f"I am writing to express my interest in {target}",
                f"I would like to be considered for {target}",
                f"I am applying for {target}",
            ],
            v,
        )
        parts = [
            _greet(f, "formal" if style in ("formal", "professional") else style, v),
            _sentences(opener, intro),
            _sentences(skills, project),
            link,
            _sentences("I would welcome the opportunity to discuss how I can contribute", "Thank you for your time and consideration"),
            _sign(f, style),
        ]
        body = "\n\n".join(x for x in parts if x)

    elif kind == "followup":
        subject = f"Following up: {f.job_title or 'my application'}" + (f" at {f.company}" if f.company else "")
        nudge = _pick(
            [
                f"I wanted to follow up on my earlier message about {target}",
                f"Just following up on my note about {target}",
                f"I hope you're well. I'm checking in regarding {target}",
            ],
            v,
        )
        rest = (
            "I understand you're busy, so no worries if now isn't a good time"
            if style != "formal"
            else "I remain very interested and would appreciate any update"
        )
        body = "\n\n".join(
            x for x in [_greet(f, style, v), _sentences(nudge, rest), _sentences("Thank you again for your time"), _sign(f, style)] if x
        )

    else:  # alumni
        cls = f" (class of {f.grad_year})" if f.grad_year else ""
        if f.college:
            same = f"I'm {f.name}, a fellow {f.college} student{cls}" if f.name else f"I'm a fellow {f.college} student{cls}"
        else:
            same = intro
        at = f" at {f.company}" if f.company else ""
        ask = _pick(
            [
                f"I'm exploring {target} and would really value your perspective on working{at}",
                f"I'm applying for {target}. Would you be open to sharing a few tips?",
                f"Would you be open to a quick chat about {target}? If it seems like a fit, I'd also be grateful for a referral",
            ],
            v,
        )
        body = "\n\n".join(
            x
            for x in [
                _greet(f, "friendly" if style != "formal" else style, v),
                _sentences(same, ask),
                _sentences(skills) if style != "short" else "",
                _sign(f, style),
            ]
            if x
        )

    return Generated(subject, body.strip(), f.missing, limit)
