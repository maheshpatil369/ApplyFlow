/* Content-script controller. The extension calls AF.run(command, args) in every frame it may access.
 * analyze -> what each question is and the proposed answer; fill -> fill known (and accepted) answers, watching for
 * fields that appear afterwards; upload; validate; next; submit (only when you confirm) -> result. */
(function (AF) {
  "use strict";
  var U = AF.utils, C = AF.confidence;
  AF.plan = AF.plan || {};

  function plan(field, data, page) {
    var cls = AF.classify(field, data.rules);
    var d = AF.decide(cls, field, data, page);
    if (d.list) {
      var multi = field.kind === "checkbox_group" || field.kind === "multiselect";
      if (field.options && field.options.length) {
        var picks = AF.decideList(field, d);
        if (!picks.length) d = { status: C.UNKNOWN, reason: "None of the options match your saved answers." };
        else if (multi) { d.optionIndexes = picks; d.display = picks.map(function (i) { return field.options[i].label; }).join(", "); }
        else { d.value = field.options[picks[0]].label; d.list = false; }
      } else if (field.kind !== "combobox") { d.value = d.value.join(", "); d.list = false; }
      else { d.value = d.value[0]; d.list = false; }
    }
    if (field.kind === "checkbox" && (d.value === "yes" || d.value === "no")) {
      d.value = d.value === "yes"; d.display = d.value ? "Tick" : "Leave unticked";
      if (!d.value) d.status = C.KNOWN;
    } else if ((d.value === "yes" || d.value === "no") && !(field.options && field.options.length) && field.kind !== "combobox") {
      d.value = d.value === "yes" ? "Yes" : "No";
    }
    if (d.numeric && field.kind !== "select" && field.kind !== "radio" && field.kind !== "combobox" && typeof d.value === "number") d.value = String(d.value);
    if (!d.list && !d.optionIndexes) d = C.finalize(d, field);
    else if (d.display === undefined) d.display = String(d.value);
    return { field: field, cls: cls, decision: d };
  }

  function summary(p) {
    var f = p.field, d = p.decision, reg = AF.registry[f.uid];
    return {
      uid: f.uid, label: (f.label || f.placeholder || f.name || "Unnamed field").slice(0, 200), kind: f.kind, required: !!f.required,
      key: p.cls.key, status: d.status, display: d.display === undefined ? "" : String(d.display).slice(0, 300), reason: d.reason || "",
      source: d.source || "", options: (f.options || []).map(function (o) { return String(o.label).slice(0, 120); }).slice(0, 80),
      answered: reg ? AF.filler.alreadyAnswered(f, reg) : false, filled: !!(reg && reg.el.dataset.afFilled),
      current: Array.isArray(f.value) ? f.value.join(", ") : String(f.value === undefined ? "" : f.value).slice(0, 200),
    };
  }

  function analyze(data) {
    var root = AF.adapter.root && document.querySelector(AF.adapter.root) || document;
    var fields = AF.detect(root);
    AF.lastFields = fields;
    var page = U.page();
    AF.plan = {};
    fields.forEach(function (f) { AF.plan[f.uid] = plan(f, data, page); });
    var b = AF.findButtons();
    var frames = Array.prototype.filter.call(document.querySelectorAll("iframe"), function (fr) {
      try { if (fr.contentDocument) return false; } catch (e) { /* cross-origin */ }
      var r = fr.getBoundingClientRect();
      return /^https?:/.test(fr.src) && r.width > 250 && r.height > 200;
    }).map(function (fr) { try { return new URL(fr.src).origin; } catch (e) { return null; } }).filter(Boolean);
    return {
      top: window === window.top, page: page, adapter: AF.adapter.name, fields: fields.map(function (f) { return summary(AF.plan[f.uid]); }),
      hasSubmit: !!b.submit, submitLabel: b.submitLabel, hasNext: !!b.next, nextLabel: b.nextLabel, frames: Array.from(new Set(frames)),
      fileInputs: AF.uploader.resumeInputs().length, check: AF.validator.check(fields),
    };
  }

  function fillOne(p, override) {
    var f = p.field, d = Object.assign({}, p.decision), reg = AF.registry[f.uid];
    if (!reg) return Promise.resolve({ uid: f.uid, ok: false, error: "gone" });
    if (override !== undefined) {
      d = { status: C.KNOWN, value: override, source: "you" };
      if (f.options && f.options.length && f.kind !== "checkbox_group") {
        var idx = f.options.map(function (o) { return o.label; }).indexOf(override);
        d.optionIndex = idx >= 0 ? idx : AF.matchOption(f.options, override);
        if (d.optionIndex < 0) return Promise.resolve({ uid: f.uid, ok: false, error: "Option not found." });
      }
      if (f.kind === "checkbox") d.value = override === true || override === "yes" || override === "Tick";
    } else if (AF.filler.alreadyAnswered(f, reg)) {
      return Promise.resolve({ uid: f.uid, ok: true, skipped: "already answered" });
    }
    return AF.filler.fill(f, d).then(function (r) { r.uid = f.uid; return r; });
  }

  var watcher = null;
  function watchNewFields(data, accept) {
    if (watcher) watcher.disconnect();
    var timer = null, stopAt = Date.now() + 12000, added = 0;
    watcher = new MutationObserver(function () {
      if (Date.now() > stopAt) { watcher.disconnect(); watcher = null; return; }
      clearTimeout(timer);
      timer = setTimeout(function () {
        var fresh = AF.detect(AF.adapter.root && document.querySelector(AF.adapter.root) || document).filter(function (f) { return !AF.plan[f.uid]; });
        if (!fresh.length) return;
        AF.lastFields = (AF.lastFields || []).concat(fresh);
        var page = U.page();
        fresh.forEach(function (f) {
          var p = AF.plan[f.uid] = plan(f, data, page);
          if (p.decision.status === C.KNOWN || accept.indexOf(f.uid) >= 0) { added++; fillOne(p); }
        });
      }, 500);
    });
    watcher.observe(document.body, { childList: true, subtree: true });
  }

  function sequential(items, fn) {
    var out = [];
    return items.reduce(function (pr, it) { return pr.then(function () { return fn(it).then(function (r) { out.push(r); }); }); }, Promise.resolve()).then(function () { return out; });
  }

  AF.run = function (cmd, args) {
    args = args || {};
    try {
      if (cmd === "ping") return Promise.resolve({ ok: true, top: window === window.top });
      if (cmd === "analyze") return Promise.resolve(analyze(args.data));
      if (cmd === "fill") {
        if (!Object.keys(AF.plan).length) analyze(args.data);
        var accept = args.accept || [], overrides = args.overrides || {};
        var todo = Object.keys(AF.plan).map(function (k) { return AF.plan[k]; }).filter(function (p) {
          var s = p.decision.status;
          if (p.field.kind === "file") return false;
          if (overrides[p.field.uid] !== undefined) return true;
          return s === C.KNOWN || (s === C.SUGGESTED && accept.indexOf(p.field.uid) >= 0);
        });
        return sequential(todo, function (p) { return fillOne(p, overrides[p.field.uid]); }).then(function (results) {
          watchNewFields(args.data, accept);
          var after = analyze(args.data);
          after.results = results;
          return after;
        });
      }
      if (cmd === "consent") {
        var p = AF.plan[args.uid], reg = p && AF.registry[args.uid];
        if (!reg) return Promise.resolve({ ok: false });
        return Promise.resolve({ ok: reg.kind === "checkbox" ? AF.checkbox.setChecked(reg.el, true) : false });
      }
      if (cmd === "upload") return AF.uploader.upload(args.file);
      if (cmd === "validate") return Promise.resolve(AF.validator.check(AF.detect()));
      if (cmd === "next") {
        var b = AF.findButtons();
        if (!b.next) return Promise.resolve({ ok: false, error: "No next-step button found." });
        U.click(b.next);
        return U.sleep(1200).then(function () { return { ok: true }; });
      }
      if (cmd === "submit") {
        if (AF.submittedAt && Date.now() - AF.submittedAt < 60000) return Promise.resolve({ ok: false, error: "Already submitted from this page — waiting for the site." });
        var check = AF.validator.check(AF.detect());
        if (check.missing.length) return Promise.resolve({ ok: false, error: "Required answers are missing.", check: check });
        if (check.captcha || check.otp) return Promise.resolve({ ok: false, verification: true, error: "Complete the verification step (CAPTCHA / code) on the page first.", check: check });
        var btns = AF.findButtons();
        if (!btns.submit) return Promise.resolve({ ok: false, error: "No submit button found on this step." });
        AF.submittedAt = Date.now();
        var href = location.href;
        setTimeout(function () { U.click(btns.submit); }, 50); // return first: the page may navigate away
        return Promise.resolve({ ok: true, clicked: btns.submitLabel, url: href });
      }
      if (cmd === "result") return Promise.resolve(AF.validator.result());
      return Promise.resolve({ ok: false, error: "unknown command" });
    } catch (e) {
      return Promise.resolve({ ok: false, error: "The page's form couldn't be read (" + (e && e.name) + ")." });
    }
  };
  AF.ready = true;
})(self.AF = self.AF || {});
