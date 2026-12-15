import { connect, disconnect, getConfig, me, normalizeServer, requestServerPermission } from "../services/authentication.js";
import { getProfile } from "../services/profile-sync.js";
import { recommendResume } from "../services/resume-sync.js";
import { checkApplied } from "../services/application-sync.js";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
let tabId = null, tab = null, state = {}, profile = null, already = null;
const accepted = new Set(), edits = {};

function send(type, extra = {}) {
  return chrome.runtime.sendMessage({ type, tabId, ...extra }).then((r) => {
    if (!r) throw new Error("The extension didn't answer. Reload the page and try again.");
    if (!r.ok) { if (r.auth) showConnect(r.error); throw new Error(r.error); }
    return r.data;
  });
}
function el(tag, attrs = {}, kids = []) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "text") n.textContent = v; else if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else if (v !== false && v != null) n.setAttribute(k, v);
  }
  kids.filter(Boolean).forEach((c) => n.append(c));
  return n;
}
function busy(btn, on, text) {
  if (on) { btn.dataset.label = btn.textContent; btn.textContent = text || "Working…"; btn.disabled = true; }
  else { btn.textContent = btn.dataset.label || btn.textContent; btn.disabled = false; }
}
function error(id, msg) { $(id).textContent = msg || ""; }

function showConnect(msg) {
  $("view-main").hidden = true; $("view-connect").hidden = false;
  $("conn").className = "dot off"; $("conn").title = "Not connected";
  error("connect-error", msg || "");
  getConfig().then(({ server }) => { if (server && !$("server").value) $("server").value = server; });
}

async function showMain(info) {
  $("view-connect").hidden = true; $("view-main").hidden = false;
  const { server } = await getConfig();
  $("conn").className = "dot on"; $("conn").title = "Connected to " + server;
  $("user").textContent = info.full_name || info.username;
  $("server-host").textContent = new URL(server).host;
  if (tab && tab.url) { try { $("site").textContent = new URL(tab.url).hostname; } catch { $("site").textContent = "—"; } }
  state = (await send("state")) || {};
  if (state.analysis) render();
}

// ------------------------------------------------------------------ rendering
const STATUS_TEXT = { analyzed: "Analysed", filled: "Ready for review", submitting: "Submitting…", submitted: "Submitted ✓",
  failed: "Submission failed", verification_required: "Verification needed", already_applied: "Already applied", unverified: "Not confirmed" };

function render() {
  const a = state.analysis;
  if (!a) return;
  $("results").hidden = false;
  $("job").textContent = [a.page.title, a.page.company].filter(Boolean).join(" · ");
  $("app-status").textContent = STATUS_TEXT[state.status] || "Analysed";
  const needs = a.fields.filter((f) => !f.answered && !f.filled && (f.status === "unknown" || f.status === "consent"));
  $("s-total").textContent = a.counts.total;
  $("s-filled").textContent = a.counts.filled;
  $("s-suggested").textContent = a.fields.filter((f) => f.status === "suggested" && !f.filled && !f.answered).length;
  $("s-missing").textContent = needs.filter((f) => f.required).length || needs.length;
  $("frames").hidden = !(a.blockedFrames && a.blockedFrames.length);
  if (a.blockedFrames && a.blockedFrames.length) {
    $("frames").replaceChildren("The application form is inside another site's frame. ",
      el("button", { class: "link", text: "Allow access to " + a.blockedFrames.map((o) => new URL(o).host).join(", "), onclick: allowFrames }));
  }
  renderReview(a);
  renderValidation(a);
  $("next").hidden = !(a.nextFrame !== undefined && a.nextLabel && !a.submitLabel);
  $("next").textContent = "Go to next step (" + (a.nextLabel || "Next") + ")";
  $("submit").textContent = a.submitLabel ? "Submit application (" + a.submitLabel + ")" : "Submit application";
  updateSubmit();
  if (state.upload) $("upload-status").textContent = state.upload.ok ? (state.upload.verified ? "Uploaded ✓" : state.upload.skipped ? "File already attached" : "Attached — check the page") : "Upload failed";
  if (state.upload && !state.upload.ok) error("main-error", state.upload.error);
  if (state.result || state.submitError) renderResult();
}

function control(f) {
  const key = f.frameId + ":" + f.uid;
  const current = edits[key] !== undefined ? edits[key] : f.display || "";
  if (f.kind === "checkbox") {
    return el("select", { "aria-label": f.label, onchange: (e) => { edits[key] = e.target.value; } }, [
      el("option", { value: "", text: "Leave as is" }), el("option", { value: "Tick", text: "Tick it", selected: current === "Tick" || null })]);
  }
  if (f.options && f.options.length && f.kind !== "checkbox_group") {
    const s = el("select", { "aria-label": f.label, onchange: (e) => { edits[key] = e.target.value; } }, [el("option", { value: "", text: "— choose —" })]);
    f.options.forEach((o) => s.append(el("option", { value: o, text: o, selected: o === current || null })));
    return s;
  }
  if (f.kind === "file" || f.kind === "checkbox_group") return el("span", { class: "small muted", text: f.kind === "file" ? "Attach on the page or use “Upload this resume”." : (f.display || "Tick on the page") });
  return el("input", { type: "text", value: current, "aria-label": f.label, oninput: (e) => { edits[key] = e.target.value; } });
}

function renderReview(a) {
  const list = $("review-list");
  const rows = a.fields.filter((f) => !f.filled && !f.answered && f.status !== "known" && f.status !== "file" && f.key !== "resume");
  $("review-count").textContent = rows.length ? `${rows.length} need you` : "nothing left";
  list.replaceChildren();
  rows.sort((x, y) => (y.required - x.required) || (x.status === "suggested") - (y.status === "suggested"));
  for (const f of rows) {
    const key = f.frameId + ":" + f.uid;
    const head = el("div", { class: "row between" }, [
      el("span", { class: "q" }, [f.label, f.required ? el("span", { class: "req", text: " *" }) : null]),
      el("span", { class: "badge " + f.status, text: f.status === "consent" ? "needs your OK" : f.status }),
    ]);
    const why = el("div", { class: "why", text: [f.reason, f.source && "Source: " + f.source].filter(Boolean).join(" ") });
    let ctl;
    if (f.status === "consent") {
      ctl = el("label", { class: "check" }, [el("input", { type: "checkbox", onchange: async (e) => {
        if (!e.target.checked) return;
        e.target.disabled = true;
        const r = await send("consent", { uid: f.uid, frameId: f.frameId }).catch((err) => ({ ok: false, error: err.message }));
        if (!r.ok) { e.target.checked = false; e.target.disabled = false; error("main-error", r.error || "Couldn't tick it — do it on the page."); }
        else refresh();
      } }), "I have read this and I agree — tick it on the page"]);
    } else {
      const acc = f.status === "suggested" ? el("label", { class: "check small" }, [el("input", { type: "checkbox", checked: accepted.has(key) || null,
        onchange: (e) => { e.target.checked ? accepted.add(key) : accepted.delete(key); } }), "Use suggestion"]) : null;
      ctl = el("div", {}, [el("div", { class: "ctl" }, [control(f)]), acc]);
    }
    list.append(el("div", { class: "item" }, [head, why, ctl]));
  }
  $("fill-reviewed").hidden = !rows.some((f) => f.status !== "consent");
}

function renderValidation(a) {
  const box = $("validation");
  const missing = [...new Set(a.missing || [])];
  const kids = [];
  if (a.verification) kids.push(el("p", { class: "warn", text: "This page has a CAPTCHA or verification code. Complete it yourself on the page." }));
  if (missing.length) kids.push(el("b", { text: `Required and still empty (${missing.length})` }), el("ul", { class: "plain" }, missing.slice(0, 15).map((m) => el("li", { text: m }))));
  if (a.errors && a.errors.length) kids.push(el("b", { text: "The site shows errors" }), el("ul", { class: "plain" }, a.errors.slice(0, 8).map((m) => el("li", { text: m }))));
  if (state.fillErrors && state.fillErrors.length) kids.push(el("p", { class: "warn small", text: "Some fields couldn't be filled: " + state.fillErrors.slice(0, 3).join("; ") }));
  if (!kids.length) kids.push(el("p", { class: "small", text: a.submitLabel ? "All required answers are in. Review the page, then submit." : "No submit button on this step yet." }));
  box.replaceChildren(...kids);
}

function updateSubmit() {
  const a = state.analysis;
  const blocked = !a || !a.submitLabel || (a.missing && a.missing.length) || a.verification || state.status === "submitted" || state.status === "submitting";
  $("submit").disabled = !$("reviewed").checked || !!blocked;
}

function renderResult() {
  const r = state.result || {};
  const msg = state.status === "submitted" ? `Submitted — the site confirmed it${r.reference ? ` (reference ${r.reference})` : ""}. Saved to your ApplyFlow applications.`
    : state.status === "already_applied" ? "The site says you already applied. Recorded in ApplyFlow."
    : state.status === "verification_required" ? "The site needs verification (CAPTCHA / code). Complete it on the page, then submit again."
    : state.status === "failed" ? "The site reported errors — fix them on the page and submit again."
    : state.status === "unverified" ? "Clicked submit, but the site showed no confirmation. Nothing was marked as applied — check the site."
    : state.submitError || "";
  $("submit-result").textContent = msg;
  $("submit-result").className = "small " + (state.status === "submitted" ? "" : "warn");
}

// ------------------------------------------------------------------ actions
async function refresh() { state = await send("state"); render(); }

async function loadResumes() {
  const sel = $("resume");
  sel.replaceChildren();
  const resumes = (profile && profile.resumes) || [];
  if (!resumes.length) { sel.append(el("option", { value: "", text: "No resumes in ApplyFlow" })); $("upload").disabled = true; return; }
  let rec = null;
  try { rec = await recommendResume((state.analysis || {}).page || {}); } catch { /* recommendation is optional */ }
  const chosen = state.resumeId || (rec && rec.recommended_id) || profile.default_resume_id || resumes[0].id;
  for (const r of resumes) {
    const tag = rec && rec.recommended_id === r.id ? " — best match" : r.default ? " — default" : "";
    sel.append(el("option", { value: String(r.id), text: r.label + tag, selected: r.id === chosen || null }));
  }
  $("resume-reason").textContent = rec ? rec.reason : "";
  $("upload").disabled = !((state.analysis || {}).uploadFrame !== undefined);
  if ($("upload").disabled) $("resume-reason").textContent = "No file upload field found on this step.";
}

async function analyze() {
  error("main-error");
  const btn = $("analyze");
  busy(btn, true, "Analysing…");
  try {
    profile = await getProfile();
    state = await send("analyze");
    render();
    await loadResumes();
    try { already = await checkApplied(state.analysis.page); } catch { already = null; }
    $("already").hidden = !(already && already.found && already.applied);
    if (already && already.applied) $("already").textContent = `ApplyFlow shows you already applied to this job${already.applied_on ? " on " + already.applied_on : ""} (stage: ${already.stage}).`;
    btn.textContent = "Fill known answers";
    busy(btn, true, "Filling…");
    state = await send("fill", { accept: [], overrides: {} });
    render();
    const fid = state.analysis.uploadFrame;
    if (fid !== undefined && $("resume").value && !state.upload) await upload();
    btn.dataset.label = "Analyse again";
  } catch (e) {
    error("main-error", e.message);
  } finally { busy(btn, false); }
}

async function fillReviewed() {
  const btn = $("fill-reviewed");
  busy(btn, true, "Filling…");
  try {
    const overrides = Object.fromEntries(Object.entries(edits).filter(([, v]) => v !== ""));
    state = await send("fill", { accept: [...accepted], overrides });
    Object.keys(edits).forEach((k) => delete edits[k]);
    accepted.clear();
    render();
  } catch (e) { error("main-error", e.message); } finally { busy(btn, false); }
}

async function upload() {
  const id = Number($("resume").value);
  if (!id) return;
  const btn = $("upload");
  busy(btn, true, "Uploading…");
  $("upload-status").textContent = "Uploading…";
  try { state = await send("upload", { resumeId: id }); render(); }
  catch (e) { error("main-error", e.message); $("upload-status").textContent = ""; }
  finally { busy(btn, false); }
}

async function allowFrames() {
  const origins = state.analysis.blockedFrames.map((o) => o + "/*");
  const ok = await chrome.permissions.request({ origins }).catch(() => false);
  if (ok) analyze();
}

async function submit() {
  const a = state.analysis;
  const dup = already && already.applied ? "\n\nApplyFlow shows you ALREADY applied to this job." : "";
  if (!confirm(`Submit this application to ${a.page.site}?\n\n${a.page.title || ""}${a.page.company ? " · " + a.page.company : ""}${dup}\n\nThe extension clicks “${a.submitLabel}” and then waits for the site to confirm.`)) return;
  // Access to this site lets the extension read the confirmation page after the site navigates.
  try { chrome.permissions.request({ origins: [new URL(a.page.url).origin + "/*"] }).catch(() => {}); } catch { /* optional */ }
  const btn = $("submit");
  busy(btn, true, "Submitting — waiting for the site…");
  try {
    await send("submit");
  } catch (e) { error("main-error", e.message); }
  finally { busy(btn, false); await refresh(); }
}

// ------------------------------------------------------------------ start
async function init() {
  if (params.get("tabId")) { tabId = Number(params.get("tabId")); tab = await chrome.tabs.get(tabId).catch(() => null); document.body.classList.add("tab"); }
  else { [tab] = await chrome.tabs.query({ active: true, currentWindow: true }); tabId = tab ? tab.id : null; }
  const cfg = await getConfig();
  if (!cfg.server || !cfg.token) return showConnect();
  try { await showMain(await me()); }
  catch (e) { if (e.name === "AuthError") showConnect(e.message); else { await showMain({ username: "offline" }); error("main-error", e.message); } }
}

$("connect-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  error("connect-error");
  const btn = e.target.querySelector("button");
  busy(btn, true, "Connecting…");
  try {
    const origin = normalizeServer($("server").value);
    if (!(await requestServerPermission(origin))) throw new Error("Chrome permission to reach " + origin + " was not granted.");
    const info = await connect(origin, $("code").value);
    $("code").value = "";
    await showMain(info);
  } catch (err) { error("connect-error", err.message); } finally { busy(btn, false); }
});
$("disconnect").addEventListener("click", async () => { if (confirm("Disconnect this browser from ApplyFlow?")) { await disconnect(); showConnect(); } });
$("open-dashboard").addEventListener("click", async () => { const { server } = await getConfig(); chrome.tabs.create({ url: server + "/auto-apply" }); });
$("analyze").addEventListener("click", analyze);
$("fill-reviewed").addEventListener("click", fillReviewed);
$("upload").addEventListener("click", upload);
$("reviewed").addEventListener("change", updateSubmit);
$("submit").addEventListener("click", submit);
$("next").addEventListener("click", async () => { const b = $("next"); busy(b, true, "Opening next step…"); try { state = await send("next"); state = await send("fill", {}); render(); } catch (e) { error("main-error", e.message); } finally { busy(b, false); } });
init();
