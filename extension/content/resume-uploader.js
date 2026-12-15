/* Puts your resume into the site's file input (the bytes come from ApplyFlow through the extension; no link or token
 * is ever placed in the page), then waits for the site to show it was accepted. */
(function (AF) {
  "use strict";
  var U = AF.utils;

  function b64ToBytes(b64) {
    var bin = atob(b64), out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  function accepts(input, name, mime) {
    var acc = (input.getAttribute("accept") || "").toLowerCase().split(",").map(function (s) { return s.trim(); }).filter(Boolean);
    if (!acc.length) return true;
    var ext = "." + name.split(".").pop().toLowerCase();
    return acc.some(function (a) { return a === ext || a === mime || (a.endsWith("/*") && mime.indexOf(a.slice(0, -1)) === 0); });
  }

  AF.uploader = {
    // Resume file inputs, best first (labelled resume/CV, then any file input).
    resumeInputs: function () {
      var inputs = Array.prototype.slice.call(document.querySelectorAll("input[type=file]")).filter(function (i) { return !i.disabled; });
      return inputs.map(function (i) {
        var f = (AF.lastFields || []).filter(function (x) { return AF.registry[x.uid] && AF.registry[x.uid].el === i; })[0];
        var label = U.norm((f && f.label) || "") + " " + U.norm(i.name + " " + i.id);
        var score = /resume|cv|curriculum/.test(label) ? 2 : /cover/.test(label) ? -1 : 1;
        return { input: i, score: score };
      }).filter(function (x) { return x.score > 0; }).sort(function (a, b) { return b.score - a.score; }).map(function (x) { return x.input; });
    },
    upload: function (file) {
      var input = this.resumeInputs()[0];
      if (!input) return Promise.resolve({ ok: false, error: "No resume upload field found on this page." });
      if (input.files && input.files.length && !input.dataset.afFilled) {
        return Promise.resolve({ ok: true, skipped: true, name: input.files[0].name, message: "A file is already attached; left as is." });
      }
      if (!accepts(input, file.name, file.mime)) {
        return Promise.resolve({ ok: false, error: "This site doesn't accept " + file.name.split(".").pop().toUpperCase() + " files here (" + input.getAttribute("accept") + ")." });
      }
      var f = new File([b64ToBytes(file.b64)], file.name, { type: file.mime });
      var dt = new DataTransfer();
      dt.items.add(f);
      input.files = dt.files;
      input.dataset.afFilled = "1";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
      var scope = input.closest("form") || document.body;
      // The area right around the file input (where sites show the attached file's name), then the whole form.
      var near = input.parentElement;
      for (var up = 0; near && up < 4 && near !== scope && U.norm(near.textContent).length < 40; up++) near = near.parentElement;
      near = near || scope;
      var fullText = function (el) {
        var clone = el.cloneNode(true);
        clone.querySelectorAll("script,style,option,select,textarea").forEach(function (n) { n.remove(); });
        return U.norm(clone.textContent);
      };
      var baseName = U.norm(file.name.replace(/\.[a-z]+$/i, ""));
      // Accepted when the file name appears in the form, or the input keeps the file and no error shows up.
      return U.waitFor(function () {
        var text = fullText(scope), local = fullText(near);
        var err = /(upload|file).{0,40}(failed|error|too large|not supported|invalid)|(failed|error).{0,30}(upload|file)/.test(local);
        if (err) return { ok: false, error: "The site reported an upload problem — attach the file yourself." };
        var busy = near.querySelector("[role=progressbar], [class*=progress i]:not([hidden]), [aria-busy=true]");
        if (busy && U.visible(busy)) return null;
        if (local.indexOf(baseName) >= 0 || text.indexOf(baseName) >= 0 || text.indexOf(U.norm(file.name)) >= 0) return { ok: true, name: file.name, verified: true };
        return null;
      }, 20000, 250).then(function (res) {
        if (res) return res;
        var kept = input.isConnected && input.files && input.files.length && input.files[0].name === file.name;
        return kept ? { ok: true, name: file.name, verified: false, message: "Attached; the site shows no confirmation — check it before submitting." }
          : { ok: false, error: "The site didn't keep the file — attach it yourself." };
      });
    },
  };
})(self.AF = self.AF || {});
