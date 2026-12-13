/* ApplyFlow offline support.
 *
 * - Keeps a copy of companies, applications and reminders in IndexedDB (refreshed from /api/sync/snapshot).
 * - Changes made without a connection go to an outbox and are pushed to /api/sync/push when the connection returns.
 *   Every change has its own id, so a retry never applies it twice; the server merges duplicates and reports conflicts.
 * - While offline, forms that would send email or contact another site are blocked: nothing is marked as done
 *   unless the server actually did it.
 * No inline scripts (strict CSP): this file is loaded on every page.
 */
(function () {
  "use strict";
  var DB_NAME = "applyflow-offline", DB_VERSION = 1, SNAPSHOT_MAX_AGE = 5 * 60 * 1000;
  var dbp = null, flushing = null, listeners = [];

  function uuid() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    var b = new Uint8Array(16); crypto.getRandomValues(b); b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
    var h = Array.prototype.map.call(b, function (x) { return (x + 256).toString(16).slice(1); }).join("");
    return h.slice(0, 8) + "-" + h.slice(8, 12) + "-" + h.slice(12, 16) + "-" + h.slice(16, 20) + "-" + h.slice(20);
  }
  function signedIn() { return document.body && document.body.hasAttribute("data-signed-in"); }
  function csrf() {
    try { return JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRF-Token"] || ""; } catch (e) { return ""; }
  }

  // ------------------------------------------------------------------ IndexedDB helpers
  function open() {
    if (!("indexedDB" in window)) return Promise.reject(new Error("IndexedDB unavailable"));
    if (dbp) return dbp;
    dbp = new Promise(function (resolve, reject) {
      var r = indexedDB.open(DB_NAME, DB_VERSION);
      r.onupgradeneeded = function () {
        var d = r.result;
        ["companies", "applications", "reminders"].forEach(function (s) { if (!d.objectStoreNames.contains(s)) d.createObjectStore(s, { keyPath: "key" }); });
        if (!d.objectStoreNames.contains("outbox")) d.createObjectStore("outbox", { keyPath: "op_id" });
        if (!d.objectStoreNames.contains("issues")) d.createObjectStore("issues", { keyPath: "op_id" });
        if (!d.objectStoreNames.contains("kv")) d.createObjectStore("kv");
      };
      r.onsuccess = function () { r.result.onversionchange = function () { r.result.close(); dbp = null; }; resolve(r.result); };
      r.onerror = function () { reject(r.error); };
    });
    return dbp;
  }
  function tx(stores, mode, fn) {
    return open().then(function (d) {
      return new Promise(function (resolve, reject) {
        var t = d.transaction(stores, mode), out;
        t.oncomplete = function () { resolve(out); };
        t.onerror = t.onabort = function () { reject(t.error); };
        out = fn(t);
      });
    });
  }
  function all(store) {
    return tx([store], "readonly", function (t) {
      var res = []; var req = t.objectStore(store).openCursor();
      req.onsuccess = function () { var c = req.result; if (c) { res.push(c.value); c.continue(); } };
      return res;
    });
  }
  function getKV(k) { return tx(["kv"], "readonly", function (t) { var box = {}; t.objectStore("kv").get(k).onsuccess = function (e) { box.v = e.target.result; }; return box; }).then(function (b) { return b.v; }); }
  function setKV(k, v) { return tx(["kv"], "readwrite", function (t) { t.objectStore("kv").put(v, k); }); }

  // ------------------------------------------------------------------ status indicator
  var state = { online: navigator.onLine, pending: 0, issues: 0, syncing: false, lastSync: null, error: "" };
  function emit() {
    document.querySelectorAll("[data-sync-status]").forEach(function (el) {
      var label, cls;
      if (!state.online) { label = "Offline" + (state.pending ? " · " + state.pending + " change" + (state.pending === 1 ? "" : "s") + " saved on this device" : ""); cls = "badge-amber"; }
      else if (state.syncing) { label = "Syncing…"; cls = "badge-blue"; }
      else if (state.error) { label = state.error; cls = "badge-red"; }
      else if (state.pending) { label = state.pending + " change" + (state.pending === 1 ? "" : "s") + " waiting to sync"; cls = "badge-amber"; }
      else if (state.issues) { label = state.issues + " sync note" + (state.issues === 1 ? "" : "s"); cls = "badge-violet"; }
      else { label = "Online · synced"; cls = "badge-green"; }
      el.textContent = label;
      el.className = cls + " whitespace-nowrap";
      el.title = state.lastSync ? "Offline copy updated " + new Date(state.lastSync).toLocaleString() : "Offline copy not downloaded yet";
      el.hidden = false;
    });
    document.documentElement.classList.toggle("is-offline", !state.online);
    listeners.forEach(function (fn) { try { fn(state); } catch (e) { /* ignore */ } });
  }
  function recount() {
    return Promise.all([all("outbox"), all("issues"), getKV("lastSync")]).then(function (r) {
      state.pending = r[0].length; state.issues = r[1].length; state.lastSync = r[2] || null; emit();
    }).catch(function () {});
  }

  // ------------------------------------------------------------------ reachability
  // navigator.onLine only knows about the network cable/Wi-Fi; "connected but no internet" still says true.
  // So every request also tells us whether ApplyFlow is reachable, and a light check runs while offline or unsynced.
  function online() { return state.online && navigator.onLine; }
  function reachable(ok) {
    if (state.online === ok) return;
    state.online = ok; emit();
    if (ok) flush();
  }
  function ping() {
    if (!navigator.onLine) { reachable(false); return Promise.resolve(false); }
    return fetch("/healthz", { cache: "no-store", credentials: "same-origin" })
      .then(function (r) { reachable(r.ok); if (r.ok && state.pending) flush(); return r.ok; }, function () { reachable(false); return false; });
  }
  setInterval(function () { if (!state.online || state.pending) ping(); }, 10000);

  // ------------------------------------------------------------------ snapshot
  function serverKey(id) { return "s:" + id; }
  function refreshSnapshot(force) {
    if (!signedIn() || !online()) return Promise.resolve(false);
    return Promise.all([getKV("lastSync"), getKV("version")]).then(function (kv) {
      var last = kv[0], pageVersion = document.body.getAttribute("data-sync-version");
      var stale = pageVersion && pageVersion !== kv[1]; // the server data changed since the copy was taken
      if (!force && !stale && last && Date.now() - last < SNAPSHOT_MAX_AGE) return false;
      return fetch("/api/sync/snapshot", { credentials: "same-origin", headers: { Accept: "application/json" } })
        .then(function (r) { reachable(true); if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); },
              function (err) { reachable(false); throw err; })
        .then(function (snap) {
          return all("outbox").then(function (outbox) {
            var pendingKeys = {};
            outbox.forEach(function (op) { if (op.local_key) pendingKeys[op.local_key] = true; });
            return tx(["companies", "applications", "reminders", "kv"], "readwrite", function (t) {
              [["companies", snap.companies], ["applications", snap.applications], ["reminders", snap.reminders]].forEach(function (pair) {
                var store = t.objectStore(pair[0]);
                var keep = [];
                var cur = store.openCursor();
                cur.onsuccess = function () {
                  var c = cur.result;
                  if (c) { if (pendingKeys[c.value.key]) keep.push(c.value); c.continue(); return; }
                  store.clear().onsuccess = function () {
                    pair[1].forEach(function (row) { row.key = serverKey(row.id); store.put(row); });
                    keep.forEach(function (row) { store.put(row); });
                  };
                };
              });
              t.objectStore("kv").put(Date.now(), "lastSync");
              t.objectStore("kv").put(snap.stages, "stages");
              t.objectStore("kv").put(snap.version, "version");
            });
          });
        }).then(function () { return recount().then(function () { return true; }); });
    }).catch(function () { return false; });
  }

  // ------------------------------------------------------------------ outbox
  // Apply the change to the local copy right away, then queue it for the server.
  function queue(op, localRow, store) {
    op.op_id = uuid();
    op.queued_at = new Date().toISOString();
    return tx(["outbox"].concat(store ? [store] : []), "readwrite", function (t) {
      if (store && localRow) { op.local_key = localRow.key; t.objectStore(store).put(localRow); }
      t.objectStore("outbox").put(op);
    }).then(recount).then(function () { if (online()) flush(); return op; });
  }

  function flush() {
    if (flushing) return flushing; // one push at a time: no duplicate requests
    if (!online() || !signedIn() || !csrf()) return Promise.resolve();
    flushing = all("outbox").then(function (ops) {
      if (!ops.length) return refreshSnapshot(false);
      ops.sort(function (a, b) { return a.queued_at < b.queued_at ? -1 : 1; });
      ops = ops.slice(0, 200);
      state.syncing = true; state.error = ""; emit();
      var send = ops.map(function (o) {
        return { op_id: o.op_id, entity: o.entity, action: o.action, entity_id: o.entity_id, client_uuid: o.client_uuid, data: o.data, base: o.base };
      });
      return fetch("/api/sync/push", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf(), Accept: "application/json" },
        body: JSON.stringify({ ops: send }),
      }).then(function (r) {
        reachable(true);
        if (r.status === 401 || r.status === 403) { state.error = "Sign in to sync"; throw new Error("auth"); }
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      }).then(function (body) {
        var byId = {}; ops.forEach(function (o) { byId[o.op_id] = o; });
        return tx(["outbox", "issues"], "readwrite", function (t) {
          (body.results || []).forEach(function (res) {
            var op = byId[res.op_id]; if (!op) return;
            t.objectStore("outbox").delete(res.op_id);
            if (res.status === "conflict" || res.status === "rejected" || res.message) {
              t.objectStore("issues").put({ op_id: res.op_id, status: res.status, op: op, result: res, at: new Date().toISOString() });
            }
          });
        }).then(function () { return refreshSnapshot(true); }).then(function () {
          var n = (body.results || []).length;
          if (n && window.quickToast) window.quickToast("Synced " + n + " offline change" + (n === 1 ? "" : "s") + ".", true);
        });
      });
    }).catch(function (err) {
      if (err instanceof TypeError) reachable(false); // network failure: the changes stay in the outbox and are retried
    }).then(function () {
      state.syncing = false; flushing = null; return recount();
    });
    return flushing;
  }

  // ------------------------------------------------------------------ public helpers
  function norm(s) { return String(s || "").toLowerCase(); }
  var CITY_ALIASES = { bangalore: "bengaluru", bengaluru: "bangalore", bombay: "mumbai", mumbai: "bombay", gurgaon: "gurugram", gurugram: "gurgaon", madras: "chennai", chennai: "madras", calcutta: "kolkata", kolkata: "calcutta" };
  function companyMatches(c, q) {
    q = norm(q).trim(); if (!q) return true;
    var terms = [q]; if (CITY_ALIASES[q]) terms.push(CITY_ALIASES[q]);
    var hay = norm([c.name, c.city, c.industry, c.company_type, c.required_skills, c.roles_of_interest].join(" | "));
    return terms.some(function (t) { return hay.indexOf(t) >= 0; });
  }
  function searchCompanies(q) {
    return all("companies").then(function (rows) {
      var nq = norm(q);
      return rows.filter(function (c) { return companyMatches(c, q); }).sort(function (a, b) {
        var an = norm(a.name).indexOf(nq) >= 0 ? 0 : 1, bn = norm(b.name).indexOf(nq) >= 0 ? 0 : 1;
        return an - bn || a.name.length - b.name.length;
      });
    }).catch(function () { return []; });
  }

  function addCompany(data) {
    var u = uuid();
    return searchCompanies(data.name).then(function (rows) {
      var same = rows.filter(function (c) { return norm(c.name).trim() === norm(data.name).trim(); })[0];
      if (same) return { duplicate: same };
      var row = { key: "c:" + u, uuid: u, id: null, name: data.name, city: data.city || "", industry: data.industry || "", company_type: data.company_type || "",
        website_url: data.website_url || "", careers_url: data.careers_url || "", notes: data.notes || "", local: true };
      return queue({ entity: "company", action: "create", client_uuid: u, data: data }, row, "companies").then(function () { return { row: row }; });
    });
  }

  function addApplication(data) {
    var u = uuid();
    return all("applications").then(function (apps) {
      var key = norm(data.company).trim() + "|" + norm(data.job_title).replace(/\s+/g, " ").trim();
      var dup = apps.filter(function (a) { return a.stage !== "Withdrawn" && norm(a.company).trim() + "|" + norm(a.job_title).replace(/\s+/g, " ").trim() === key; })[0];
      if (dup) return { duplicate: dup };
      var row = { key: "a:" + u, uuid: u, id: null, company: data.company, company_id: data.company_id || null, job_title: data.job_title,
        stage: data.stage || "Interested", job_url: data.job_url || "", deadline: data.deadline || null, notes: data.notes || "",
        updated_at: new Date().toISOString(), created_at: new Date().toISOString(), local: true };
      return queue({ entity: "application", action: "create", client_uuid: u, data: data }, row, "applications").then(function () { return { row: row }; });
    });
  }

  function updateApplication(row, changes) {
    var base = {}; Object.keys(changes).forEach(function (k) { base[k] = row["_base_" + k] !== undefined ? row["_base_" + k] : row[k]; });
    var next = Object.assign({}, row, changes);
    Object.keys(changes).forEach(function (k) { if (next["_base_" + k] === undefined) next["_base_" + k] = row[k]; });
    next.updated_at = new Date().toISOString();
    if (changes.stage === "Applied") changes.changed_on = new Date().toISOString().slice(0, 10);
    var op = { entity: "application", action: "update", data: changes, base: base };
    if (row.id) op.entity_id = row.id; else op.client_uuid = row.uuid;
    return queue(op, next, "applications");
  }

  function addReminder(data) {
    var u = uuid();
    var row = { key: "r:" + u, uuid: u, id: null, title: data.title, kind: data.kind, due_at: data.due_on + "T" + (data.due_time || "09:00"), application_id: data.application_id || null, done: false, local: true };
    return queue({ entity: "reminder", action: "create", client_uuid: u, data: data }, row, "reminders");
  }

  function dismissIssue(opId) { return tx(["issues"], "readwrite", function (t) { t.objectStore("issues").delete(opId); }).then(recount); }

  function wipe() {
    return new Promise(function (resolve) {
      var go = function () { var r = indexedDB.deleteDatabase(DB_NAME); r.onsuccess = r.onerror = r.onblocked = function () { resolve(); }; };
      if (window.caches) caches.keys().then(function (ks) { ks.forEach(function (k) { if (k.indexOf("applyflow-") === 0) caches.open(k).then(function (c) { c.delete("/offline"); }); }); }).catch(function () {});
      if (dbp) dbp.then(function (d) { d.close(); dbp = null; go(); }, go); else go();
    });
  }

  window.ApplyFlowOffline = {
    all: all, getKV: getKV, searchCompanies: searchCompanies, companyMatches: companyMatches, addCompany: addCompany, addApplication: addApplication,
    updateApplication: updateApplication, addReminder: addReminder, flush: flush, refresh: refreshSnapshot, dismissIssue: dismissIssue,
    state: state, online: online, ping: ping, onChange: function (fn) { listeners.push(fn); fn(state); },
  };

  // ------------------------------------------------------------------ page wiring
  window.addEventListener("online", function () { ping(); });
  window.addEventListener("offline", function () { reachable(false); });
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "visible") ping().then(function (ok) { if (ok) flush(); }); });

  // Offline: block forms that need the server (sending email, imports, ...). Forms marked data-offline-form queue instead.
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (online() || !form || (form.method || "").toLowerCase() !== "post") return;
    var kind = form.getAttribute("data-offline-form");
    e.preventDefault(); e.stopImmediatePropagation();
    if (kind === "application") {
      var fd = new FormData(form);
      var data = { company: String(fd.get("company") || "").trim(), company_id: fd.get("company_id") ? Number(fd.get("company_id")) : null,
        job_title: String(fd.get("job_title") || "").trim(), stage: String(fd.get("stage") || "Interested"), job_url: String(fd.get("job_url") || "").trim(),
        deadline: String(fd.get("deadline") || "") || null, notes: String(fd.get("notes") || "") };
      if (!data.company || !data.job_title) { if (window.quickToast) window.quickToast("Company and job title are required.", false); return; }
      addApplication(data).then(function (res) {
        if (res.duplicate) { if (window.quickToast) window.quickToast("You already track this job at " + data.company + " (" + res.duplicate.stage + ").", false); return; }
        if (window.quickToast) window.quickToast("Saved on this device. It will sync when you're back online.", true);
        window.location.href = "/offline#applications";
      });
      return;
    }
    if (window.quickToast) window.quickToast("You're offline. This needs a connection — nothing was sent or saved.", false);
  }, true);

  // Log out: remove the offline copy (warn if changes have not synced yet).
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form || form.getAttribute("action") !== "/logout" || form.hasAttribute("data-wiped")) return;
    e.preventDefault();
    all("outbox").catch(function () { return []; }).then(function (ops) {
      if (ops.length && !window.confirm(ops.length + " offline change(s) have not synced yet and will be lost. Log out anyway?")) return;
      wipe().then(function () { form.setAttribute("data-wiped", ""); form.submit(); });
    });
  });

  function start() {
    emit();
    if (!("indexedDB" in window)) return;
    recount().then(function () {
      if (document.body.hasAttribute("data-offline-app")) { ping(); return; }
      if (signedIn() && online()) {
        flush().then(function () { return refreshSnapshot(false); }).then(function () {
          if (navigator.serviceWorker && navigator.serviceWorker.controller) navigator.serviceWorker.controller.postMessage("refresh-offline-page");
        });
      }
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
