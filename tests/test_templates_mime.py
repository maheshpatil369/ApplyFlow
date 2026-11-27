"""Template rendering (missing variables), lint, and MIME multipart structure."""

from __future__ import annotations

import pytest

from app.services.email_utils import build_message, is_valid_email_syntax, lint_email, text_to_html, to_gmail_raw
from app.services.templating_engine import DEFAULT_TEMPLATES, build_values, relevant_skills, render
from tests.conftest import decode_raw, fixture_bytes


class P:
    full_name = "Asha Rao"
    skills = ["Python", "SQL"]
    portfolio_url = ""
    github_url = "https://github.com/asha"
    linkedin_url = ""
    education = ""
    graduation_year = None


def test_missing_variables_drop_sentences_never_braces() -> None:
    t = DEFAULT_TEMPLATES[0]
    values = build_values(profile=P(), company="Acme", job_title="Python Developer", job_skills=["Java", "Go"])
    res = render(t["subject"], t["body"], values)
    assert "{" not in res.subject + res.body and "}" not in res.body
    assert "hands-on experience" not in res.body  # relevant_skills empty -> sentence omitted
    assert "relevant_skills" in res.missing
    assert res.subject == "Application for Python Developer — Asha Rao"
    assert res.body.startswith("Hello Acme Hiring Team,")
    assert "GitHub: https://github.com/asha" in res.body


def test_relevant_skills_only_claims_known_skills() -> None:
    assert relevant_skills(["Python", "Kubernetes", "SQL"], ["python", "sql"]) == ["Python", "SQL"]
    values = build_values(profile=P(), company="Acme", job_title="Dev", job_skills=["Python", "Kubernetes"])
    assert values["relevant_skills"] == "Python"


def test_subject_segment_dropped_and_empty_subject_error() -> None:
    res = render("Application for {job_title} — {candidate_name}", "Hi", {"job_title": "Dev"})
    assert res.subject == "Application for Dev"
    res2 = render("{job_title}", "Hi", {})
    assert res2.subject == "" and res2.errors


def test_unknown_variable_reported() -> None:
    res = render("Hi", "Hello {compnay}. Thanks for reading.", {"company": "Acme"})
    assert res.unknown == ["compnay"] and res.body == "Thanks for reading."
    assert any("Unknown variables" in w for w in res.warnings)


def test_recruiter_first_name() -> None:
    v = build_values(profile=P(), company="Acme", job_title="Dev", contact_name="Priya Sharma")
    assert v["recruiter_name_or_team"] == "Priya"
    assert build_values(profile=P(), company="", job_title="Dev", contact_name="HR Team")["recruiter_name_or_team"] == "Hiring Team"


def test_lint() -> None:
    assert lint_email("RE: hello", "body", "initial").errors
    assert not lint_email("Re: hello", "body", "followup").errors
    w = lint_email("Application", "URGENT!! guaranteed best candidate " * 3, "initial").warnings
    assert any("Spam-like" in x for x in w) and any("exclamation" in x for x in w)


def test_email_syntax() -> None:
    assert is_valid_email_syntax("first.last+jobs@sub.example.co.in")
    for bad in ("a@b", "a..b@example.com", "no-at.example.com", "a@-bad.com", "x" * 65 + "@example.com"):
        assert not is_valid_email_syntax(bad)


def _msg(attachment=None, **kw):  # type: ignore[no-untyped-def]
    return build_message(
        from_name="Asha Rao",
        from_email="asha@gmail.com",
        to_email="hr@acme.example.org",
        subject="Application",
        body_text="Hello\n\nLine <b>x</b> https://github.com/asha",
        message_id="<m1@gmail.com>",
        attachment=attachment,
        **kw,
    )


def test_mime_structure_with_attachment() -> None:
    pdf = fixture_bytes("resume_backend.pdf")
    msg = decode_raw(to_gmail_raw(_msg(("Asha_Rao_Resume.pdf", pdf))))
    assert msg.get_content_type() == "multipart/mixed"
    parts = list(msg.iter_parts())
    assert [p.get_content_type() for p in parts] == ["multipart/alternative", "application/pdf"]
    alt = [p.get_content_type() for p in parts[0].iter_parts()]
    assert alt == ["text/plain", "text/html"]
    assert parts[1].get_filename() == "Asha_Rao_Resume.pdf"
    assert parts[1].get_content() == pdf
    html = parts[0].get_body(("html",)).get_content()
    assert "&lt;b&gt;x&lt;/b&gt;" in html and '<a href="https://github.com/asha">' in html
    assert msg["Message-ID"] == "<m1@gmail.com>"


def test_mime_without_attachment_and_reply_headers() -> None:
    msg = decode_raw(to_gmail_raw(_msg(in_reply_to="<orig@gmail.com>")))
    assert msg.get_content_type() == "multipart/alternative"
    assert msg["In-Reply-To"] == "<orig@gmail.com>" and msg["References"] == "<orig@gmail.com>"


def test_mime_rejects_header_injection_and_non_pdf() -> None:
    with pytest.raises(ValueError):
        build_message(
            from_name="x",
            from_email="a@gmail.com",
            to_email="b@example.org",
            subject="Hi\nBcc: evil@x.com",
            body_text="x",
            message_id="<1@x>",
        )
    with pytest.raises(ValueError):
        _msg(("x.pdf", b"MZ not a pdf"))


def test_text_to_html_escapes() -> None:
    assert "<script>" not in text_to_html("<script>alert(1)</script>")
