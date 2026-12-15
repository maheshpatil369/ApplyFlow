/* Before submitting: required answers still empty, visible validation errors, CAPTCHA / OTP steps. After submitting:
 * did the site confirm it? (Clicking the button is never treated as success.) */
(function (AF) {
  "use strict";
  var U = AF.utils;
  var SUCCESS = [/thank(s| you)[^.]{0,40}(for )?(applying|your application|your interest|submitting)/, /application (has been |was |is )?(successfully )?(submitted|received|sent|complete)/,
    /we('ve| have) received your application/, /you('ve| have) (successfully )?applied/, /your application is on its way/, /successfully applied/, /application submitted/];
  var ALREADY = [/you('ve| have) already applied/, /already (submitted|applied)/, /duplicate application/];
  var REF = /\b(?:reference|application|confirmation|tracking|candidate)\s*(?:number|no\.?|id|#|code)\s*[:#-]?\s*([A-Z0-9][A-Z0-9-]{3,30})\b/i;

  function captcha(doc) {
    var hit = doc.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], iframe[src*="captcha"], .g-recaptcha, .h-captcha, .cf-turnstile, [data-sitekey]');
    return !!(hit && (U.visible(hit) || hit.matches(".g-recaptcha,.h-captcha,.cf-turnstile,[data-sitekey]")));
  }
  function otp(doc) {
    return Array.prototype.some.call(doc.querySelectorAll("input"), function (i) {
      return U.visible(i) && /\b(otp|one[- ]time|verification code|security code|passcode)\b/i.test((i.getAttribute("aria-label") || "") + " " + (i.name || "") + " " + (i.placeholder || "") + " " + (i.id || ""));
    });
  }
  function errors(doc) {
    var out = [];
    doc.querySelectorAll('[aria-invalid="true"]').forEach(function (el) {
      if (!U.visible(el)) return;
      var f = (AF.lastFields || []).filter(function (x) { return AF.registry[x.uid] && AF.registry[x.uid].el === el; })[0];
      var msg = el.getAttribute("aria-errormessage") && doc.getElementById(el.getAttribute("aria-errormessage"));
      out.push(U.clean((f ? f.label + ": " : "") + (msg ? U.textOf(msg) : "invalid")).slice(0, 200));
    });
    doc.querySelectorAll('[role=alert], .error, .field-error, [class*="error-message" i], [class*="errorMessage" i], [data-automation-id="errorMessage"]').forEach(function (el) {
      var t = U.textOf(el);
      if (t && U.visible(el) && t.length < 200 && out.indexOf(t) < 0) out.push(t);
    });
    return out.slice(0, 20);
  }

  AF.validator = {
    captcha: captcha,
    check: function (fields) {
      var missing = [];
      (fields || AF.detect()).forEach(function (f) {
        var reg = AF.registry[f.uid];
        if (!reg || !f.required) return;
        var empty;
        if (f.kind === "radio" || f.kind === "checkbox_group") empty = !reg.members.some(function (m) { return m.checked; });
        else if (f.kind === "checkbox") empty = !reg.el.checked;
        else if (f.kind === "file") empty = !(reg.el.files && reg.el.files.length);
        else if (f.kind === "select") empty = !reg.el.value;
        else if (f.kind === "combobox") empty = !f.value;
        else empty = !U.clean(reg.el.value);
        if (empty) missing.push(f.label || f.name || "Unnamed field");
      });
      return { missing: missing, errors: errors(document), captcha: captcha(document), otp: otp(document) };
    },
    result: function () {
      var text = U.norm(document.body ? document.body.innerText || U.textOf(document.body) : "");
      var url = location.href.toLowerCase();
      var ref = ((document.body && document.body.innerText) || "").match(REF);
      if (ALREADY.some(function (r) { return r.test(text); })) return { state: "already_applied" };
      if (SUCCESS.some(function (r) { return r.test(text); }) || /(thank-?you|confirmation|success|submitted|application-complete)/.test(url.split("?")[0])) {
        return { state: "submitted", reference: ref ? ref[1] : "" };
      }
      if (captcha(document) || otp(document)) return { state: "verification_required" };
      var errs = errors(document);
      if (errs.length) return { state: "failed", errors: errs };
      return { state: "pending" };
    },
  };
})(self.AF = self.AF || {});
