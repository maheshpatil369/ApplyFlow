from __future__ import annotations

import re


def _token(c) -> str:
    r = c.post("/auto-apply/connect", data={"csrf_token": c.csrf, "label": "Test Chrome"})
    m = re.search(r'id="ext-token"[^>]*>(afx_[^<]+)<', r.text)
    assert m, r.text[:500]
    return m.group(1)


def test_page_and_settings_roundtrip(auth_client, db) -> None:
    from app.services.common import get_profile

    c = auth_client
    assert c.get("/auto-apply").status_code == 200
    r = c.post(
        "/auto-apply",
        data={
            "csrf_token": c.csrf,
            "__lists": "job_types,employment_types,work_modes",
            "full_name": "Asha Rao",
            "contact_email": "asha@example.com",
            "city": "Pune",
            "expected_salary_min": "600000",
            "expected_salary_preferred": "800,000",
            "expected_salary_max": "1000000",
            "salary_currency": "INR",
            "salary_period": "annual",
            "willing_to_relocate": "yes",
            "job_types": ["Permanent", "Internship"],
            "work_modes": ["remote"],
            "skills": "Python, React",
            "requires_sponsorship": "no",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    p = get_profile(db)
    db.refresh(p)
    assert p.full_name == "Asha Rao" and p.skills == ["Python", "React"] and p.work_modes == ["remote"]
    bad = c.post(
        "/auto-apply", data={"csrf_token": c.csrf, "expected_salary_min": "900", "expected_salary_max": "100"}, follow_redirects=True
    )
    assert "minimum" in bad.text
    tok = _token(c)
    h = {"Authorization": f"Bearer {tok}"}
    data = c.get("/api/ext/profile", headers=h).json()
    assert data["profile"]["first_name"] == "Asha" and data["settings"]["expected_salary_preferred"] == 800000
    assert data["settings"]["willing_to_relocate"] == "yes" and data["settings"]["job_types"] == ["Permanent", "Internship"]
    assert any(r["key"] == "relocate" for r in data["rules"])
    # dashboard change -> extension sees it (same source of truth) and the version changes
    v1 = data["version"]
    c.post("/auto-apply", data={"csrf_token": c.csrf, "willing_to_relocate": "no"})
    data2 = c.get("/api/ext/profile", headers=h).json()
    assert data2["settings"]["willing_to_relocate"] == "no" and data2["version"] != v1


def test_token_auth(auth_client, client, db) -> None:
    c = auth_client
    assert c.get("/api/ext/me").status_code == 401
    assert c.get("/api/ext/me", headers={"Authorization": "Bearer afx_wrong"}).status_code == 401
    tok = _token(c)
    h = {"Authorization": f"Bearer {tok}"}
    assert c.get("/api/ext/me", headers=h).json()["token_label"] == "Test Chrome"
    from app.models import ExtensionToken

    assert db.query(ExtensionToken).one().token_hash != tok  # only the hash is stored
    assert c.post("/api/ext/logout", headers=h).status_code == 200
    assert c.get("/api/ext/me", headers=h).status_code == 401


def test_runs_and_verified_submission(auth_client, db) -> None:
    from app.models import Application, AutofillRun

    c = auth_client
    h = {"Authorization": f"Bearer {_token(c)}"}
    base = {
        "client_run_id": "run_12345678",
        "url": "https://jobs.example.com/1",
        "site": "jobs.example.com",
        "company": "Example Corp",
        "job_title": "Backend Engineer",
        "filled_count": 9,
        "field_count": 12,
        "missing": ["Cover letter"],
    }
    r = c.post("/api/ext/runs", json={**base, "status": "ready_for_review"}, headers=h).json()
    assert r["status"] == "ready_for_review" and db.query(Application).count() == 0
    # clicking submit without a confirmation from the site is not a submission
    r = c.post("/api/ext/runs", json={**base, "status": "submitted", "verified": False}, headers=h).json()
    assert r["status"] == "ready_for_review" and db.query(Application).count() == 0
    r = c.post("/api/ext/runs", json={**base, "status": "submitted", "verified": True, "reference": "REF-9"}, headers=h).json()
    a = db.query(Application).one()
    assert r["status"] == "submitted" and a.stage == "Applied" and a.portal_applied_at and a.portal_reference == "REF-9"
    # retry / second run for the same job: no duplicate application, no downgrade
    c.post("/api/ext/runs", json={**base, "status": "failed"}, headers=h)
    c.post("/api/ext/runs", json={**base, "client_run_id": "run_other_123", "status": "submitted", "verified": True}, headers=h)
    assert db.query(Application).count() == 1 and db.query(AutofillRun).filter_by(client_run_id="run_12345678").one().status == "submitted"
    chk = c.get("/api/ext/applications/check", params={"url": "https://jobs.example.com/1"}, headers=h).json()
    assert chk["found"] and chk["applied"]
    assert c.post("/api/ext/runs", json={**base, "client_run_id": "x", "status": "draft"}, headers=h).status_code == 400
    assert "Backend Engineer" in c.get("/auto-apply").text


def test_resume_file_and_rules(auth_client, db, tmp_path) -> None:
    from app.models import AnswerRule

    c = auth_client
    h = {"Authorization": f"Bearer {_token(c)}"}
    assert c.get("/api/ext/resumes/999/file", headers=h).status_code == 404
    c.get("/auto-apply")
    rule = db.query(AnswerRule).filter_by(key="relocate").one()
    c.post(
        "/auto-apply/rules",
        data={
            "csrf_token": c.csrf,
            f"answer_{rule.id}": "yes",
            "new_question": "Do you have a driving licence?",
            "new_patterns": "driving license; two-wheeler licence",
            "new_answer": "no",
        },
    )
    db.refresh(rule)
    assert rule.answer == "yes"
    custom = db.query(AnswerRule).filter_by(builtin=False).one()
    assert custom.patterns == ["driving license", "two-wheeler licence"] and custom.answer == "no"
    rules = {r["key"]: r for r in c.get("/api/ext/profile", headers=h).json()["rules"]}
    assert rules["relocate"]["answer"] == "yes" and custom.key in rules
