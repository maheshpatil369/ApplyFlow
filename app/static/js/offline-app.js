/* The /offline page: browse and edit the copy kept in IndexedDB (see offline.js). Built with DOM APIs only. */
(function () {
  "use strict";
  var OA = window.ApplyFlowOffline;
  var root = document.body;
  if (!OA || !root.hasAttribute("data-offline-app")) return;

  var PENDING = ["Interested", "Saved", "To Apply", "Preparing Application", "On Hold"];
  var SUBMITTED = ["Applied", "Assessment", "Interview", "Offer", "Selected", "Rejected", "On Hold"];
  var data = { companies: [], applications: [], reminders: [], stages: [], issues: [], lastSync: null };
  var selected = null;

  function $(sel) { return document.querySelector(sel); }
  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") n.textContent = attrs[k];
      else if (k === "class") n.className = attrs[k];
      else if (k.indexOf("on") === 0) n.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] !== null && attrs[k] !== undefined && attrs[k] !== false) n.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return n;
  }
  function safeUrl(u) { return /^https?:\/\//i.test(u || "") ? u : null; }
  function extLink(href, label) {
    if (!safeUrl(href)) return null;
    return el("a", { href: href, target: "_blank", rel: "noopener noreferrer", class: "btn-secondary btn-sm", text: label + " ↗",
      title: "Opens in a new tab (needs internet)" });
  }
  function toast(t, ok) { if (window.quickToast) window.quickToast(t, ok); }
  function norm(s) { return String(s || "").toLowerCase(); }
  function appliedCompanyKeys() {
    var s = {};
    data.applications.forEach(function (a) { if (SUBMITTED.indexOf(a.stage) >= 0) { if (a.company_id) s["id:" + a.company_id] = 1; s["n:" + norm(a.company).trim()] = 1; } });
    return s;
  }

  function load() {
    return Promise.all([OA.all("companies"), OA.all("applications"), OA.all("reminders"), OA.getKV("stages"), OA.all("issues"), OA.getKV("lastSync")])
      .then(function (r) {
        data.companies = r[0].sort(function (a, b) { return a.name.localeCompare(b.name); });
        data.applications = r[1].sort(function (a, b) { return String(b.updated_at).localeCompare(String(a.updated_at)); });
        data.reminders = r[2].filter(function (x) { return !x.done; }).sort(function (a, b) { return String(a.due_at).localeCompare(String(b.due_at)); });
        data.stages = r[3] || ["Interested", "Saved", "To Apply", "Preparing Application", "Applied", "Assessment", "Interview", "Offer", "Selected", "Rejected", "On Hold", "Withdrawn"];
        data.issues = r[4]; data.lastSync = r[5];
        renderAll();
      }).catch(function () {
        $("[data-oa-updated]").textContent = "This browser can't store an offline copy (private browsing?).";
      });
  }

  function renderAll() { renderStats(); renderIssues(); renderCompanies(); renderApps(); renderReminders(); fillSelects(); }

  function stat(label, value, sub) {
    return el("div", { class: "stat" }, [el("div", { class: "stat-label", text: label }), el("div", { class: "stat-value", text: String(value) }), sub ? el("div", { class: "stat-sub", text: sub }) : null]);
  }
  function renderStats() {
    var a = data.applications, count = function (list) { return a.filter(function (x) { return list.indexOf(x.stage) >= 0; }).length; };
    var applied = appliedCompanyKeys(), appliedN = data.companies.filter(function (c) { return applied["id:" + c.id] || applied["n:" + norm(c.name).trim()]; }).length;
    var box = $("[data-oa-stats]"); box.textContent = "";
    [stat("Companies", data.companies.length, appliedN + " applied to"), stat("Tracked jobs", a.length, count(PENDING) + " pending"),
     stat("Submitted", count(SUBMITTED)), stat("Interviews", count(["Interview", "Assessment"])), stat("Offers", count(["Offer", "Selected"])),
     stat("Rejected", count(["Rejected"]))].forEach(function (n) { box.appendChild(n); });
    $("[data-oa-updated]").textContent = data.lastSync ? "Offline copy last updated " + new Date(data.lastSync).toLocaleString() + "." :
      "No offline copy yet — open ApplyFlow once while online and signed in.";
  }

  function renderIssues() {
    var box = $("[data-oa-issues]"); box.textContent = "";
    if (!data.issues.length) return;
    var list = el("ul", { class: "mt-2 space-y-2 text-sm" });
    data.issues.forEach(function (i) {
      var what = (i.op.entity || "") + " " + (i.op.action || "") + ((i.op.data && (i.op.data.job_title || i.op.data.name || i.op.data.title)) ? ": " + (i.op.data.job_title || i.op.data.name || i.op.data.title) : "");
      var msg = i.status === "conflict" ? "Changed on another device first. Kept the newer value" + (i.result.conflicts && i.result.conflicts.stage ? " (status: " + i.result.conflicts.stage.server + "; yours: " + i.result.conflicts.stage.yours + ")" : "") + (i.result.conflicts && i.result.conflicts.notes ? "; your notes were added below the newer notes" : "") + "."
        : i.status === "rejected" ? "Not saved: " + (i.result.error || "invalid data") : (i.result.message || "Merged with an existing record.");
      list.appendChild(el("li", { class: "flex flex-wrap items-start justify-between gap-2" }, [
        el("span", {}, [el("strong", { text: what }), document.createTextNode(" — " + msg)]),
        el("span", { class: "flex gap-1" }, [i.result.id && i.op.entity === "application" ? el("a", { href: "/applications/" + i.result.id, class: "btn-ghost btn-sm", text: "Open" }) : null,
          el("button", { type: "button", class: "btn-ghost btn-sm", text: "Dismiss", onclick: function () { OA.dismissIssue(i.op_id).then(load); } })]),
      ]));
    });
    box.appendChild(el("div", { class: "alert-warning mb-4" }, [el("div", { class: "w-full" }, [el("strong", { text: "Sync notes" }), list])]));
  }

  function renderCompanies() {
    var q = $("[data-oa-q]").value, onlyNew = $("[data-oa-notapplied]").checked, applied = appliedCompanyKeys();
    var rows = data.companies.filter(function (c) {
      return OA.companyMatches(c, q) && (!onlyNew || !(applied["id:" + c.id] || applied["n:" + norm(c.name).trim()]));
    });
    $("[data-oa-ccount]").textContent = rows.length + " of " + data.companies.length + " companies";
    var ul = $("[data-oa-clist]"); ul.textContent = "";
    rows.slice(0, 300).forEach(function (c) {
      ul.appendChild(el("li", {}, [el("button", { type: "button", class: "block w-full px-4 py-2.5 text-left hover:bg-slate-50 dark:hover:bg-slate-800/50" + (selected === c.key ? " bg-slate-50 dark:bg-slate-800/50" : ""),
        onclick: function () { selected = c.key; renderCompanies(); showCompany(c); } }, [
        el("span", { class: "block font-medium text-slate-900", text: c.name + (c.local ? " (not synced yet)" : "") }),
        el("span", { class: "block truncate text-xs text-slate-500", text: [c.city, c.industry, c.company_type].filter(Boolean).join(" · ") }),
      ])]));
    });
    if (rows.length > 300) ul.appendChild(el("li", { class: "px-4 py-2 text-xs text-slate-500", text: "Showing 300 — refine the search." }));
    if (!rows.length) ul.appendChild(el("li", { class: "px-4 py-3 text-sm text-slate-500", text: data.companies.length ? "No company matches." : "No companies in the offline copy yet." }));
  }

  function showCompany(c) {
    var box = $("[data-oa-cdetail]"); box.textContent = "";
    box.appendChild(el("h2", { text: c.name }));
    var dl = el("dl", { class: "kv mt-3" });
    [["Locations", c.city], ["Industry", c.industry], ["Type", c.company_type], ["Work mode", c.remote_policy], ["Fit priority", c.fit_priority],
     ["Relevant roles", c.roles_of_interest], ["Skills", c.required_skills], ["Status", c.status], ["Notes", c.notes]].forEach(function (p) {
      if (p[1]) { dl.appendChild(el("dt", { text: p[0] })); dl.appendChild(el("dd", { class: "whitespace-pre-wrap break-words", text: p[1] })); }
    });
    box.appendChild(dl);
    box.appendChild(el("div", { class: "mt-3 flex flex-wrap gap-2" }, [extLink(c.careers_url, "Careers"), extLink(c.website_url, "Website"), extLink(c.linkedin_url, "LinkedIn"),
      el("button", { type: "button", class: "btn-primary btn-sm", text: "Track application", onclick: function () { tab("add"); $("#oa-ac").value = c.name; $("#oa-at").focus(); } }),
      c.id ? el("a", { href: "/companies/" + c.id, class: "btn-ghost btn-sm", text: "Full page (online)" }) : null]));
    var apps = data.applications.filter(function (a) { return (c.id && a.company_id === c.id) || norm(a.company) === norm(c.name); });
    if (apps.length) {
      box.appendChild(el("h3", { class: "mt-4 text-sm font-semibold", text: "Your applications here" }));
      var ul = el("ul", { class: "mt-1 text-sm" });
      apps.forEach(function (a) { ul.appendChild(el("li", { text: a.job_title + " — " + a.stage })); });
      box.appendChild(ul);
    }
  }

  function renderApps() {
    var q = norm($("[data-oa-aq]").value).trim(), st = $("[data-oa-astage]").value;
    var ul = $("[data-oa-alist]"); ul.textContent = "";
    var rows = data.applications.filter(function (a) { return (!st || a.stage === st) && (!q || norm(a.company + " " + a.job_title + " " + a.notes).indexOf(q) >= 0); });
    if (!rows.length) { ul.appendChild(el("li", { class: "card card-body text-sm text-slate-500", text: data.applications.length ? "No application matches." : "No applications yet." })); return; }
    rows.slice(0, 200).forEach(function (a) {
      var sel = el("select", { class: "select", "aria-label": "Status of " + a.job_title });
      data.stages.forEach(function (s) { var o = el("option", { text: s, value: s }); if (s === a.stage) o.selected = true; sel.appendChild(o); });
      var notes = el("textarea", { class: "textarea", rows: "2", "aria-label": "Notes for " + a.job_title });
      notes.value = a.notes || "";
      var save = el("button", { type: "button", class: "btn-primary btn-sm", text: "Save", onclick: function () {
        var ch = {};
        if (sel.value !== a.stage) ch.stage = sel.value;
        if (notes.value !== (a.notes || "")) ch.notes = notes.value;
        if (!Object.keys(ch).length) { toast("Nothing changed.", true); return; }
        save.disabled = true;
        OA.updateApplication(a, ch).then(function () { toast(OA.online() ? "Saved — syncing…" : "Saved on this device; it will sync when you're online.", true); load(); });
      } });
      ul.appendChild(el("li", { class: "card card-body" }, [
        el("div", { class: "flex flex-wrap items-start justify-between gap-2" }, [
          el("div", { class: "min-w-0" }, [el("p", { class: "font-medium text-slate-900", text: a.job_title + (a.local ? " (not synced yet)" : "") }),
            el("p", { class: "text-xs text-slate-500", text: a.company + (a.deadline ? " · deadline " + a.deadline : "") + (a.applied_on ? " · applied " + a.applied_on : "") })]),
          el("div", { class: "flex gap-2" }, [extLink(a.job_url, "Job link"), a.id ? el("a", { href: "/applications/" + a.id, class: "btn-ghost btn-sm", text: "Full page" }) : null]),
        ]),
        el("div", { class: "mt-3 grid gap-2 sm:grid-cols-[12rem_1fr_auto] sm:items-start" }, [sel, notes, save]),
      ]));
    });
  }

  function renderReminders() {
    var ul = $("[data-oa-rlist]"); ul.textContent = "";
    var today = new Date().toISOString().slice(0, 10);
    var items = data.reminders.map(function (r) { return { day: String(r.due_at).slice(0, 10), title: r.title, kind: r.kind, local: r.local }; });
    data.applications.forEach(function (a) {
      if (a.deadline && PENDING.indexOf(a.stage) >= 0) items.push({ day: a.deadline, title: "Apply by: " + a.job_title + " at " + a.company, kind: "deadline" });
      if (a.next_followup_on && ["Offer", "Selected", "Rejected", "Withdrawn"].indexOf(a.stage) < 0) items.push({ day: a.next_followup_on, title: "Follow up: " + a.job_title + " at " + a.company, kind: "followup" });
    });
    items.sort(function (x, y) { return x.day.localeCompare(y.day); });
    if (!items.length) { ul.appendChild(el("li", { class: "px-5 py-3 text-sm text-slate-500", text: "Nothing scheduled." })); return; }
    items.forEach(function (it) {
      ul.appendChild(el("li", { class: "flex flex-wrap items-center gap-3 px-5 py-2.5 text-sm" }, [
        el("span", { class: "w-24 shrink-0 " + (it.day < today ? "font-semibold text-red-600" : "text-slate-600"), text: it.day + (it.day < today ? " (overdue)" : "") }),
        el("span", { class: "badge-slate", text: it.kind }), el("span", { class: "min-w-0 flex-1", text: it.title + (it.local ? " (not synced yet)" : "") })]));
    });
  }

  function fillSelects() {
    var a = $("[data-oa-astage]"), cur = a.value; a.textContent = ""; a.appendChild(el("option", { value: "", text: "Any" }));
    data.stages.forEach(function (s) { var o = el("option", { value: s, text: s }); if (s === cur) o.selected = true; a.appendChild(o); });
    var b = $("[data-oa-stage-select]"), cb = b.value || "Interested"; b.textContent = "";
    data.stages.forEach(function (s) { var o = el("option", { value: s, text: s }); if (s === cb) o.selected = true; b.appendChild(o); });
    var dl = $("#oa-company-list"); dl.textContent = "";
    data.companies.slice(0, 2000).forEach(function (c) { dl.appendChild(el("option", { value: c.name })); });
  }

  function tab(name) {
    document.querySelectorAll("[data-oa-panel]").forEach(function (p) { p.hidden = p.getAttribute("data-oa-panel") !== name; });
    document.querySelectorAll("[data-oa-tab]").forEach(function (b) {
      var on = b.getAttribute("data-oa-tab") === name;
      b.className = (on ? "btn-primary" : "btn-secondary") + " btn-sm"; b.setAttribute("aria-selected", on ? "true" : "false");
    });
    if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
  }

  document.querySelectorAll("[data-oa-tab]").forEach(function (b) { b.addEventListener("click", function () { tab(b.getAttribute("data-oa-tab")); }); });
  ["[data-oa-q]", "[data-oa-notapplied]"].forEach(function (s) { $(s).addEventListener("input", renderCompanies); });
  ["[data-oa-aq]", "[data-oa-astage]"].forEach(function (s) { $(s).addEventListener("input", renderApps); });
  $("[data-oa-sync]").addEventListener("click", function () {
    if (!OA.online()) { OA.ping(); toast("Still offline — changes stay saved on this device.", false); return; }
    if (!root.hasAttribute("data-signed-in")) { location.href = "/login?next=/offline"; return; }
    OA.flush().then(function () { return OA.refresh(true); }).then(load);
  });

  document.querySelectorAll("[data-oa-form]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      e.preventDefault(); e.stopImmediatePropagation();
      var fd = new FormData(form), kind = form.getAttribute("data-oa-form"), d = {};
      fd.forEach(function (v, k) { d[k] = String(v).trim(); });
      var btn = form.querySelector("button"); btn.disabled = true;
      var done = function (msg, ok) { btn.disabled = false; toast(msg, ok); if (ok) { form.reset(); load(); } };
      var bad = ["website_url", "careers_url", "job_url"].filter(function (k) { return d[k] && !safeUrl(d[k]); });
      if (bad.length) { done("Links must start with http:// or https://", false); return; }
      var p;
      if (kind === "company") p = OA.addCompany(d).then(function (r) { return r.duplicate ? done(r.duplicate.name + " is already in your directory.", false) : done("Company saved.", true); });
      else if (kind === "application") {
        var match = data.companies.filter(function (c) { return norm(c.name) === norm(d.company); })[0];
        if (match && match.id) d.company_id = match.id; else if (match) d.company_uuid = match.uuid;
        if (!d.deadline) d.deadline = null;
        p = OA.addApplication(d).then(function (r) { return r.duplicate ? done("You already track this job (" + r.duplicate.stage + ").", false) : done("Application saved.", true); });
      } else p = OA.addReminder(d).then(function () { done("Reminder saved.", true); });
      p.catch(function () { done("Could not save on this device.", false); });
    }, true);
  });

  OA.onChange(function (s) {
    $("[data-oa-online-link]").hidden = !s.online;
    if (!s.syncing) load();
  });
  tab((location.hash || "#companies").slice(1).replace(/[^a-z]/g, "") || "companies");
  if (!document.querySelector('[data-oa-panel="' + (location.hash.slice(1) || "companies") + '"]')) tab("companies");
  var d = new Date(); var rd = document.getElementById("oa-rd"); if (rd) rd.value = d.toISOString().slice(0, 10);
})();
