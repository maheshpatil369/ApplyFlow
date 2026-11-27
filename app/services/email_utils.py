"""Email address validation, deliverability linting, and MIME message construction."""

from __future__ import annotations

import base64
import html
import re
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formataddr, formatdate, make_msgid

# ---------------------------------------------------------------- address validation

_LOCAL = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
EMAIL_SYNTAX = re.compile(rf"^{_LOCAL}@(?:{_LABEL}\.)+[A-Za-z]{{2,24}}$")
ROLE_PLACEHOLDER_DOMAINS = {"example.com", "example.org", "example.net", "test.com", "domain.com", "email.com"}


def normalize_email(value: str) -> str:
    return (value or "").strip().strip("<>").lower()


def is_valid_email_syntax(value: str) -> bool:
    v = normalize_email(value)
    if not v or len(v) > 254 or "@" not in v:
        return False
    local, _, domain = v.rpartition("@")
    if len(local) > 64 or ".." in v:
        return False
    return bool(EMAIL_SYNTAX.match(v)) and not domain.startswith("-")


def is_placeholder_domain(value: str) -> bool:
    return normalize_email(value).rpartition("@")[2] in ROLE_PLACEHOLDER_DOMAINS


def mx_check(value: str, timeout: float = 4.0) -> str:
    """Domain-level signal only. Returns 'mx_found', 'no_mx', or 'dns_error'.

    An MX record does NOT prove that the mailbox exists.
    """
    import dns.exception
    import dns.resolver

    domain = normalize_email(value).rpartition("@")[2]
    if not domain:
        return "no_mx"
    resolver = dns.resolver.Resolver()
    resolver.lifetime = timeout
    try:
        answers = resolver.resolve(domain, "MX")
        return "mx_found" if len(answers) else "no_mx"
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return "no_mx"
    except (dns.exception.DNSException, OSError):
        return "dns_error"


# ---------------------------------------------------------------- content lint

SPAM_PHRASES = [
    "act now",
    "urgent",
    "guaranteed",
    "100%",
    "risk free",
    "click here",
    "limited time",
    "dear sir/madam",
    "to whom it may concern",
    "best candidate",
    "you won't regret",
    "free",
    "$$$",
    "mass mail",
    "kindly do the needful",
]
URL_RX = re.compile(r"https?://[^\s<>\"]+")


@dataclass
class LintResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    word_count: int = 0


def lint_email(subject: str, body: str, kind: str = "initial") -> LintResult:
    res = LintResult()
    res.word_count = len(re.findall(r"\b[\w'’-]+\b", body))
    if not subject.strip():
        res.errors.append("Subject is empty.")
    if not body.strip():
        res.errors.append("Body is empty.")
    if re.search(r"\{[a-zA-Z_]+\}", subject + body):
        res.errors.append("Unfilled template variable in subject/body.")
    if kind != "followup" and re.match(r"^\s*(re|fwd?)\s*:", subject, re.I):
        res.errors.append("Subject starts with 'Re:'/'Fwd:' but this is not a reply — that is deceptive.")
    letters = [c for c in subject if c.isalpha()]
    if letters and sum(c.isupper() for c in letters) / len(letters) > 0.7 and len(letters) > 8:
        res.warnings.append("Subject is mostly capital letters.")
    if "!!" in subject + body:
        res.warnings.append("Avoid multiple exclamation marks.")
    if kind != "followup" and not 80 <= res.word_count <= 150:
        res.warnings.append(f"Body is {res.word_count} words; 80–150 is recommended for a cold application email.")
    low = (subject + " " + body).lower()
    hits = [p for p in SPAM_PHRASES if re.search(rf"(?<!\w){re.escape(p)}(?!\w)", low)]
    if hits:
        res.warnings.append("Spam-like phrases: " + ", ".join(hits))
    links = URL_RX.findall(body)
    if len(links) > 3:
        res.warnings.append(f"{len(links)} links in body; keep it to 3 or fewer.")
    return res


# ---------------------------------------------------------------- MIME


def text_to_html(text: str) -> str:
    """Clean HTML alternative: escaped paragraphs, line breaks, and linked http(s) URLs."""
    paragraphs = re.split(r"\n\s*\n", text.strip())
    out = []
    for p in paragraphs:
        escaped = html.escape(p)
        escaped = URL_RX.sub(lambda m: f'<a href="{m.group(0)}">{m.group(0)}</a>', escaped)
        out.append("<p>" + escaped.replace("\n", "<br>\n") + "</p>")
    return (
        '<!DOCTYPE html><html><body style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#111">'
        + "\n".join(out)
        + "</body></html>"
    )


def new_message_id(sender_email: str) -> str:
    domain = sender_email.rpartition("@")[2] or "applyflow.local"
    return make_msgid(domain=domain)


def build_message(
    *,
    from_name: str,
    from_email: str,
    to_email: str,
    subject: str,
    body_text: str,
    message_id: str,
    attachment: tuple[str, bytes] | None = None,
    in_reply_to: str = "",
    references: str = "",
) -> EmailMessage:
    """multipart/mixed( multipart/alternative(text/plain, text/html), application/pdf ) — or just
    multipart/alternative when there is no attachment. Attachments are never placed inside the
    alternative part."""
    if "\n" in subject or "\r" in subject:
        raise ValueError("Header injection attempt in subject")
    for v in (to_email, from_email):
        if not is_valid_email_syntax(v):
            raise ValueError(f"Invalid address: {v!r}")
    msg = EmailMessage(policy=SMTP)
    msg["From"] = formataddr((from_name, from_email)) if from_name else from_email
    msg["To"] = to_email
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False, usegmt=True)
    msg["Message-ID"] = message_id
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = references or in_reply_to
    msg["X-Mailer"] = "ApplyFlow"
    msg.set_content(body_text, subtype="plain", charset="utf-8")
    msg.add_alternative(text_to_html(body_text), subtype="html", charset="utf-8")
    if attachment is not None:
        filename, data = attachment
        if not data.startswith(b"%PDF-"):
            raise ValueError("Attachment is not a PDF")
        msg.add_attachment(data, maintype="application", subtype="pdf", filename=filename)
    return msg


def to_gmail_raw(msg: EmailMessage) -> str:
    return base64.urlsafe_b64encode(msg.as_bytes()).decode().rstrip("=")
