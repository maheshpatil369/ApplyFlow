import io

from openpyxl import Workbook


def _xlsx():
    wb = Workbook()
    ws = wb.active
    ws.title = "Companies"
    ws.append(["Company", "City", "Industry", "Company Type", "Website", "Careers page", "LinkedIn", "Skills"])
    ws.append(
        [
            "Acme Labs",
            "Bengaluru; Pune",
            "SaaS",
            "Startup",
            "https://acme.example",
            "https://acme.example/careers",
            "Not in source",
            "Python, React",
        ]
    )
    ws.append(["Beta Corp", "Mumbai", "Fintech", "MNC", "https://beta.example", "", "", ""])
    c = wb.create_sheet("HR")
    c.append(["Company", "Contact name", "Email", "Designation"])
    c.append(["Acme Labs", "Asha", "asha@acme.example", "Recruiter"])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_pages(auth_client):
    c = auth_client
    r = c.post(
        "/companies/import",
        files={"file": ("c.xlsx", _xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"csrf_token": c.csrf},
        follow_redirects=True,
    )
    assert r.status_code == 200 and "Preview" in r.text, r.text[:3000]
    url = str(r.url)
    r = c.post(url + "/commit", data={"csrf_token": c.csrf}, follow_redirects=True)
    assert "Imported" in r.text
    for u in [
        "/companies",
        "/companies?view=table&city=bangalore",
        "/companies/discover",
        "/companies/import",
        "/companies/1",
        "/companies/lookup?q=acm",
    ]:
        r = c.get(u)
        assert r.status_code == 200, (u, r.text[:2000])
    t = c.get("/companies?city=bangalore").text
    t = t[t.index('id="main"') :].split("</datalist>", 1)[1]
    assert "Acme Labs" in t and 'href="/companies/2"' not in t


def test_app_picker_and_dedupe(auth_client, db):
    from app.models import Application, Company

    c = auth_client
    co = Company(name="Acme Labs", city="Bengaluru", careers_url="https://acme.example/jobs", industry="SaaS")
    db.add(co)
    db.commit()
    assert c.get("/companies/lookup?q=bangalore").json()["results"][0]["name"] == "Acme Labs"
    assert c.get("/companies/lookup?q=saas").json()["results"]
    assert c.get(f"/applications/new?company_id={co.id}").status_code == 200
    r = c.post(
        "/applications/new",
        data={
            "csrf_token": c.csrf,
            "company": "Acme Labs",
            "company_id": co.id,
            "job_title": "Backend Engineer",
            "stage": "To Apply",
            "job_url": "https://acme.example/jobs/1",
            "deadline": "2027-01-10",
            "job_description": "Python",
        },
    )
    a = db.query(Application).one()
    assert (a.company_id, a.stage, a.job_url, str(a.deadline)) == (co.id, "To Apply", "https://acme.example/jobs/1", "2027-01-10")
    r = c.post(
        "/applications/new", data={"csrf_token": c.csrf, "company": "acme labs", "job_title": "Backend  engineer"}, follow_redirects=False
    )
    assert r.headers["location"].endswith(f"/applications/{a.id}") and db.query(Application).count() == 1
    r = c.post("/applications/new", data={"csrf_token": c.csrf, "company": "NewCo", "job_title": "SDE"})
    assert db.query(Company).filter_by(name="NewCo").one().id == db.query(Application).filter_by(company="NewCo").one().company_id
    c.post("/applications/new", data={"csrf_token": c.csrf, "company": "X", "job_title": "Y", "job_url": "javascript:alert(1)"})
    assert db.query(Application).filter_by(company="X").count() == 0
    assert c.get(f"/applications/{a.id}").status_code == 200


def test_reminders(auth_client, db):
    from datetime import date, timedelta

    from app.models import Application, Reminder

    c = auth_client
    a = Application(company="Acme", job_title="SDE", deadline=date.today() + timedelta(days=3), stage="To Apply")
    db.add(a)
    db.commit()
    c.post(
        "/reminders",
        data={"csrf_token": c.csrf, "title": "Ping recruiter", "kind": "followup", "due_on": str(date.today()), "application_id": a.id},
    )
    r = db.query(Reminder).one()
    assert r.application_id == a.id
    t = c.get("/reminders").text
    assert "Ping recruiter" in t and "Apply by: SDE at Acme" in t
    c.post(f"/reminders/{r.id}/done", data={"csrf_token": c.csrf})
    db.refresh(r)
    assert r.done_at
    c.post(f"/reminders/{r.id}/delete", data={"csrf_token": c.csrf})
    assert db.query(Reminder).count() == 0
    assert c.get(f"/reminders?application_id={a.id}").status_code == 200


def test_dashboard_tracker(auth_client, db):
    from datetime import date

    from app.models import Application, Company

    c = auth_client
    db.add(Company(name="Acme", city="Bengaluru"))
    db.commit()
    c.post("/applications/new", data={"csrf_token": c.csrf, "company": "Acme", "job_title": "SDE", "deadline": str(date.today())})
    a = db.query(Application).one()
    c.post(f"/applications/{a.id}/stage", data={"csrf_token": c.csrf, "stage": "Interview"})
    t = c.get("/").text
    assert "Career progress" in t and "Bengaluru" in t
    for u in ["/applications/timeline", "/applications/timeline?company=Acme", "/applications/calendar", "/applications/board"]:
        r = c.get(u)
        assert r.status_code == 200, u
    assert "SDE" in c.get("/applications/timeline?company=Acme").text


def test_sync_api(auth_client, db):
    import uuid

    from app.models import Application, Company, SyncOp

    c = auth_client
    h = {"X-CSRF-Token": c.csrf}
    db.add(Company(name="Acme Labs", norm_name="acme labs", city="Bengaluru"))
    db.commit()
    snap = c.get("/api/sync/snapshot").json()
    assert snap["companies"][0]["name"] == "Acme Labs" and "To Apply" in snap["stages"]
    cu, au, op1, op2 = (str(uuid.uuid4()) for _ in range(4))
    ops = [
        {"op_id": op1, "entity": "company", "action": "create", "client_uuid": cu, "data": {"name": "Offline Co", "city": "Pune"}},
        {
            "op_id": op2,
            "entity": "application",
            "action": "create",
            "client_uuid": au,
            "data": {"company": "Offline Co", "company_uuid": cu, "job_title": "SDE", "stage": "To Apply"},
        },
    ]
    r = c.post("/api/sync/push", json={"ops": ops}, headers=h).json()["results"]
    assert [x["status"] for x in r] == ["applied", "applied"]
    r2 = c.post("/api/sync/push", json={"ops": ops}, headers=h).json()["results"]  # replay
    assert [x["status"] for x in r2] == ["applied", "applied"] and db.query(Application).count() == 1
    a = db.query(Application).one()
    assert a.company_id == db.query(Company).filter_by(name="Offline Co").one().id
    # same company/title from another device -> merged, not duplicated
    r = c.post(
        "/api/sync/push",
        json={
            "ops": [
                {
                    "op_id": str(uuid.uuid4()),
                    "entity": "application",
                    "action": "create",
                    "client_uuid": str(uuid.uuid4()),
                    "data": {"company": "offline co", "job_title": "sde", "notes": "from phone"},
                }
            ]
        },
        headers=h,
    ).json()["results"]
    assert r[0]["status"] == "merged" and db.query(Application).count() == 1
    # update with a stale base -> conflict, server value kept
    c.post(f"/applications/{a.id}/stage", data={"csrf_token": c.csrf, "stage": "Interview"})
    r = c.post(
        "/api/sync/push",
        json={
            "ops": [
                {
                    "op_id": str(uuid.uuid4()),
                    "entity": "application",
                    "action": "update",
                    "entity_id": a.id,
                    "data": {"stage": "Rejected"},
                    "base": {"stage": "To Apply"},
                }
            ]
        },
        headers=h,
    ).json()["results"]
    db.refresh(a)
    assert r[0]["status"] == "conflict" and a.stage == "Interview"
    r = c.post(
        "/api/sync/push",
        json={
            "ops": [
                {
                    "op_id": str(uuid.uuid4()),
                    "entity": "application",
                    "action": "update",
                    "entity_id": a.id,
                    "data": {"stage": "Offer", "notes": "great"},
                    "base": {"stage": "Interview", "notes": a.notes},
                }
            ]
        },
        headers=h,
    ).json()["results"]
    db.refresh(a)
    assert r[0]["status"] == "applied" and a.stage == "Offer" and a.notes == "great"
    # company created offline with an existing name -> merged
    r = c.post(
        "/api/sync/push",
        json={"ops": [{"op_id": str(uuid.uuid4()), "entity": "company", "action": "create", "data": {"name": "ACME labs", "city": "x"}}]},
        headers=h,
    ).json()["results"]
    assert r[0]["status"] == "merged" and db.query(Company).filter_by(name="Acme Labs").one().city == "Bengaluru"
    bad = c.post("/api/sync/push", json={"ops": [{"op_id": str(uuid.uuid4()), "entity": "email", "action": "send"}]}, headers=h)
    assert bad.json()["results"][0]["status"] == "rejected"
    assert c.post("/api/sync/push", json={"ops": []}).status_code == 403  # no CSRF header
    assert db.query(SyncOp).count() >= 6
    assert c.get("/offline").status_code == 200 and "data-signed-in" in c.get("/offline").text
    sw = c.get("/sw.js").text
    assert "/offline" in sw and "__ASSETS__" not in sw


def test_import_dry_run_saves_nothing(db):
    from app.models import Company, Contact
    from app.services.company_import import import_workbook

    res = import_workbook(db, _xlsx(), "c.xlsx", dry_run=True)
    assert res.total("created") >= 3
    db.expire_all()
    assert db.query(Company).count() == 0 and db.query(Contact).count() == 0
    import_workbook(db, _xlsx(), "c.xlsx")
    db.commit()
    assert db.query(Company).count() == 2 and db.query(Contact).count() == 1
