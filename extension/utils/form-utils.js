/* Shared DOM helpers for the content scripts (classic scripts; everything lives on self.AF). */
(function (AF) {
  "use strict";
  var U = AF.utils = AF.utils || {};

  U.norm = function (s) {
    return String(s == null ? "" : s).toLowerCase().replace(/[’']/g, "'").replace(/[^a-z0-9+#.'%$₹€£/ -]+/g, " ").replace(/\s+/g, " ").trim();
  };
  U.clean = function (s) { return String(s == null ? "" : s).replace(/\s+/g, " ").trim(); };
  U.sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };

  U.visible = function (el) {
    if (!el || !el.isConnected) return false;
    if (el.closest("[hidden],[aria-hidden=true]") && !el.matches("input[type=file]")) return false;
    var st = getComputedStyle(el);
    if (st.display === "none" || st.visibility === "hidden") return false;
    return el.getClientRects().length > 0;
  };

  // Text of an element without the text of form controls inside it.
  U.textOf = function (el) {
    if (!el) return "";
    var clone = el.cloneNode(true);
    clone.querySelectorAll("input,select,textarea,button,script,style,option,[aria-hidden=true]").forEach(function (n) { n.remove(); });
    return U.clean(clone.textContent).slice(0, 400);
  };

  U.byIds = function (ids, root) {
    return String(ids || "").split(/\s+/).map(function (id) { return id && (root || document).getElementById(id); })
      .filter(Boolean).map(U.textOf).join(" ");
  };

  // React, Vue and Angular keep their own copy of an input's value; setting it through the prototype setter and
  // firing input/change makes them register the change (a plain el.value = x is ignored by React).
  U.setNativeValue = function (el, value) {
    var proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, "value");
    el.focus && el.focus();
    if (desc && desc.set) desc.set.call(el, value); else el.value = value;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new FocusEvent("blur", { bubbles: false }));
    el.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
  };

  U.click = function (el) {
    if (!el) return;
    try { el.scrollIntoView({ block: "center", inline: "nearest" }); } catch (e) { /* detached */ }
    var opts = { bubbles: true, cancelable: true, view: window };
    el.dispatchEvent(new PointerEvent("pointerdown", opts));
    el.dispatchEvent(new MouseEvent("mousedown", opts));
    el.dispatchEvent(new PointerEvent("pointerup", opts));
    el.dispatchEvent(new MouseEvent("mouseup", opts));
    el.click();
  };

  U.key = function (el, key) {
    ["keydown", "keyup"].forEach(function (t) { el.dispatchEvent(new KeyboardEvent(t, { key: key, bubbles: true, cancelable: true })); });
  };

  U.waitFor = function (fn, timeout, interval) {
    timeout = timeout || 3000; interval = interval || 100;
    var start = Date.now();
    return new Promise(function (resolve) {
      (function tick() {
        var v; try { v = fn(); } catch (e) { v = null; }
        if (v) return resolve(v);
        if (Date.now() - start > timeout) return resolve(null);
        setTimeout(tick, interval);
      })();
    });
  };

  U.uid = function (el) {
    if (!el.dataset.afUid) el.dataset.afUid = "f" + (++AF._uidSeq || (AF._uidSeq = 1));
    return el.dataset.afUid;
  };
  AF._uidSeq = AF._uidSeq || 0;

  U.page = function () {
    // Company and job title from structured data first (JobPosting), then the page itself.
    var company = "", title = "", desc = "";
    document.querySelectorAll('script[type="application/ld+json"]').forEach(function (s) {
      try {
        var d = JSON.parse(s.textContent); var list = Array.isArray(d) ? d : (d["@graph"] || [d]);
        list.forEach(function (x) {
          if (x && x["@type"] === "JobPosting") {
            title = title || U.clean(x.title);
            company = company || U.clean(x.hiringOrganization && (x.hiringOrganization.name || x.hiringOrganization));
            desc = desc || U.clean(String(x.description || "").replace(/<[^>]+>/g, " ")).slice(0, 5000);
          }
        });
      } catch (e) { /* not JSON */ }
    });
    var og = function (p) { var m = document.querySelector('meta[property="' + p + '"]'); return m ? U.clean(m.content) : ""; };
    company = company || og("og:site_name");
    var h1 = document.querySelector("h1");
    title = title || (h1 && U.textOf(h1)) || og("og:title") || U.clean(document.title);
    if (!desc) {
      var main = document.querySelector("[class*=description i], #content, main, article");
      desc = main ? U.textOf(main).slice(0, 5000) : "";
    }
    return { url: location.href, site: location.hostname, company: company.slice(0, 200), title: title.slice(0, 300), description: desc };
  };
})(self.AF = self.AF || {});
