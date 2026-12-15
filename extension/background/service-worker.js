// Background service worker: injects the form engine into the page (only after you click the extension), runs
// commands in every frame it may access, and handles the reviewed submission so it survives the popup closing.
import { getProfile } from "../services/profile-sync.js";
import { fetchResume } from "../services/resume-sync.js";
import { saveRun } from "../services/application-sync.js";
import { sessionGet, sessionSet } from "../utils/storage.js";

const CONTENT_FILES = [
  "utils/form-utils.js", "utils/field-mapping.js",
  "brain/question-classifier.js", "brain/answer-matcher.js", "brain/salary-engine.js", "brain/confidence-engine.js", "brain/decision-engine.js",
  "content/adapters.js", "content/field-detector.js", "content/dropdown-handler.js", "content/checkbox-handler.js",
  "content/form-filler.js", "content/resume-uploader.js", "content/application-validator.js", "content/content.js",
];
const submitting = new Set();

async function ensureInjected(tabId) {
  let ready = [];
  try {
    ready = await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: () => !!(self.AF && self.AF.ready) });
  } catch (e) {
    throw new Error("This page can't be read by extensions (browser pages, the Web Store, or no access yet).");
  }
  const missing = ready.filter((r) => !r.result).map((r) => r.frameId);
  if (missing.length) {
    await chrome.scripting.executeScript({ target: { tabId, frameIds: missing }, files: CONTENT_FILES }).catch(() => {});
  }
}

async function run(tabId, cmd, args = {}, frameId) {
  await ensureInjected(tabId);
  const target = frameId === undefined ? { tabId, allFrames: true } : { tabId, frameIds: [frameId] };
  const results = await chrome.scripting.executeScript({
    target, func: (c, a) => (self.AF && self.AF.run ? self.AF.run(c, a) : null), args: [cmd, args],
  });
  return results.filter((r) => r.result).map((r) => ({ frameId: r.frameId, ...r.result }));
}

function stateKey(tabId) { return `tab:${tabId}`; }
async function getState(tabId) { return (await sessionGet(stateKey(tabId))) || {}; }
async function setState(tabId, patch) {
  const s = { ...(await getState(tabId)), ...patch, updatedAt: Date.now() };
  await sessionSet(stateKey(tabId), s);
  return s;
}

function summarize(frames) {
  const fields = frames.flatMap((f) => f.fields.map((x) => ({ ...x, frameId: f.frameId })));
  const top = frames.find((f) => f.top) || frames[0] || {};
  const form = frames.find((f) => f.fields.length) || top;
  const count = (st) => fields.filter((x) => x.status === st && !x.answered).length;
  const missing = frames.flatMap((f) => (f.check ? f.check.missing : []));
  return {
    page: top.page || {}, adapter: (form && form.adapter) || "", fields,
    counts: { total: fields.length, filled: fields.filter((x) => x.filled || x.answered).length, known: count("known"), suggested: count("suggested"),
      unknown: count("unknown"), consent: fields.filter((x) => x.status === "consent").length },
    missing, errors: frames.flatMap((f) => (f.check ? f.check.errors : [])),
    verification: frames.some((f) => f.check && (f.check.captcha || f.check.otp)),
    submitFrame: (frames.find((f) => f.hasSubmit) || {}).frameId, submitLabel: (frames.find((f) => f.hasSubmit) || {}).submitLabel || "",
    nextFrame: (frames.find((f) => f.hasNext) || {}).frameId, nextLabel: (frames.find((f) => f.hasNext) || {}).nextLabel || "",
    uploadFrame: (frames.find((f) => f.fileInputs > 0) || {}).frameId,
    blockedFrames: [...new Set(frames.flatMap((f) => f.frames || []))],
  };
}

function runPayload(state, status, extra = {}) {
  const a = state.analysis || {};
  return {
    client_run_id: state.runId, url: (a.page || {}).url, site: (a.page || {}).site, company: (a.page || {}).company,
    job_title: (a.page || {}).title, status, resume_id: state.resumeId || null,
    filled_count: (a.counts || {}).filled || 0, field_count: (a.counts || {}).total || 0,
    missing: a.missing || [], errors: a.errors || [], ...extra,
  };
}

async function analyze(tabId) {
  const data = await getProfile();
  const frames = await run(tabId, "analyze", { data });
  const analysis = summarize(frames);
  const prev = await getState(tabId);
  const runId = prev.runId && prev.url === analysis.page.url ? prev.runId : crypto.randomUUID().replace(/-/g, "");
  return setState(tabId, { analysis, runId, url: analysis.page.url, status: prev.url === analysis.page.url ? prev.status : "analyzed" });
}

async function fill(tabId, { accept = [], overrides = {} } = {}) {
  const data = await getProfile();
  const state = await getState(tabId);
  // accept / overrides are keyed "frameId:uid" (field ids are only unique within one frame)
  const byFrame = {};
  (state.analysis ? state.analysis.fields : []).forEach((f) => { byFrame[f.frameId] = byFrame[f.frameId] || { accept: [], overrides: {} }; });
  accept.forEach((k) => { const [fid, uid] = k.split(":"); if (byFrame[fid]) byFrame[fid].accept.push(uid); });
  Object.entries(overrides).forEach(([k, v]) => { const [fid, uid] = k.split(":"); if (byFrame[fid]) byFrame[fid].overrides[uid] = v; });
  const frames = [];
  const targets = Object.keys(byFrame).length ? Object.keys(byFrame).map(Number) : [undefined];
  for (const frameId of targets) {
    const opts = frameId === undefined ? { accept: [], overrides: {} } : byFrame[frameId];
    const res = await run(tabId, "fill", { data, accept: opts.accept, overrides: opts.overrides }, frameId);
    frames.push(...res);
  }
  const fresh = await run(tabId, "analyze", { data });
  const analysis = summarize(fresh.length ? fresh : frames);
  const errors = frames.flatMap((f) => (f.results || []).filter((r) => !r.ok && r.error).map((r) => r.error));
  const s = await setState(tabId, { analysis, status: "filled", fillErrors: errors });
  saveRun(runPayload(s, analysis.missing.length ? "draft" : "ready_for_review")).catch(() => {});
  return s;
}

async function upload(tabId, resumeId) {
  const state = await getState(tabId);
  const frameId = state.analysis && state.analysis.uploadFrame;
  const file = await fetchResume(resumeId);
  const [res] = await run(tabId, "upload", { file }, frameId);
  await setState(tabId, { resumeId, upload: res || { ok: false, error: "No upload field found." } });
  return analyze(tabId); // re-read the page: the resume field is no longer "missing"
}

async function submit(tabId) {
  if (submitting.has(tabId)) return { ok: false, error: "Already submitting this application." };
  const state = await getState(tabId);
  if (state.status === "submitted") return { ok: false, error: "This application was already submitted." };
  submitting.add(tabId);
  try {
    const frameId = state.analysis ? state.analysis.submitFrame : undefined;
    const [clicked] = await run(tabId, "submit", {}, frameId);
    if (!clicked || !clicked.ok) {
      const status = clicked && clicked.verification ? "verification_required" : state.status;
      const s = await setState(tabId, { status, submitError: clicked ? clicked.error : "Couldn't reach the form." });
      if (status === "verification_required") saveRun(runPayload(s, "verification_required")).catch(() => {});
      return { ok: false, error: s.submitError };
    }
    await setState(tabId, { status: "submitting", submitError: "" });
    // Wait for the site's answer: a confirmation page or message, an error, or a verification step.
    let result = { state: "pending" };
    for (let i = 0; i < 30 && result.state === "pending"; i++) {
      await new Promise((r) => setTimeout(r, 1000));
      try {
        const frames = await run(tabId, "result", {});
        const decisive = frames.find((f) => f.state === "submitted") || frames.find((f) => f.state === "already_applied")
          || frames.find((f) => f.state === "verification_required") || frames.find((f) => f.state === "failed");
        if (decisive) result = decisive;
      } catch (e) { /* page navigating, or no access to the new page yet */ }
    }
    const status = result.state === "pending" ? "ready_for_review" : result.state;
    const s = await setState(tabId, { status: result.state === "pending" ? "unverified" : status, result });
    const saved = await saveRun(runPayload(s, status, {
      verified: status === "submitted", reference: result.reference || "",
      errors: [...(result.errors || []), ...(result.state === "pending" ? ["Clicked submit, but the site showed no confirmation. Check the site; nothing was marked as applied."] : [])],
    })).catch((e) => ({ error: e.message }));
    await setState(tabId, { saved });
    return { ok: status === "submitted", status, result, saved };
  } finally {
    submitting.delete(tabId);
  }
}

const HANDLERS = {
  state: ({ tabId }) => getState(tabId),
  analyze: ({ tabId }) => analyze(tabId),
  fill: ({ tabId, accept, overrides }) => fill(tabId, { accept, overrides }),
  consent: async ({ tabId, uid, frameId }) => {
    const [r] = await run(tabId, "consent", { uid }, frameId);
    if (r && r.ok) await analyze(tabId); // re-read the page so the missing list and counts are current
    return r || { ok: false };
  },
  upload: ({ tabId, resumeId }) => upload(tabId, resumeId),
  validate: async ({ tabId }) => (await run(tabId, "validate", {})),
  next: async ({ tabId }) => {
    const st = await getState(tabId);
    const [r] = await run(tabId, "next", {}, st.analysis ? st.analysis.nextFrame : undefined);
    await new Promise((res) => setTimeout(res, 800));
    await analyze(tabId);
    return r || { ok: false };
  },
  submit: ({ tabId }) => submit(tabId),
  reset: async ({ tabId }) => { await chrome.storage.session.remove(stateKey(tabId)); return {}; },
};

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id || !HANDLERS[msg && msg.type]) return false;
  HANDLERS[msg.type](msg).then((r) => sendResponse({ ok: true, data: r }), (e) => sendResponse({ ok: false, error: e.message || String(e), auth: e.name === "AuthError" }));
  return true;
});

chrome.tabs.onRemoved.addListener((tabId) => { chrome.storage.session.remove(stateKey(tabId)); });
