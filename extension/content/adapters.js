/* Site-specific help, only where the common engine needs it (labels in unusual places, submit buttons, "next" steps).
 * The common engine works without an adapter. */
(function (AF) {
  "use strict";
  var U = AF.utils, host = location.hostname;
  var ADAPTERS = [
    { name: "Workday", test: /myworkdayjobs\.com|workday\.com/,
      label: function (el) { var f = el.closest('[data-automation-id^="formField"]'); var l = f && f.querySelector("label, legend"); return l ? U.textOf(l) : ""; },
      submit: '[data-automation-id="bottom-navigation-next-button"], [data-automation-id="submitButton"]',
      next: '[data-automation-id="bottom-navigation-next-button"]' },
    { name: "Greenhouse", test: /greenhouse\.io/, submit: '#submit_app, button[type=submit]' },
    { name: "Lever", test: /lever\.co/, label: function (el) { var q = el.closest(".application-question"); var t = q && q.querySelector(".application-label"); return t ? U.textOf(t) : ""; },
      submit: '#btn-submit, button[type=submit]' },
    { name: "LinkedIn", test: /linkedin\.com/, root: ".jobs-easy-apply-modal, .jobs-easy-apply-content",
      label: function (el) { var g = el.closest(".fb-dash-form-element, .jobs-easy-apply-form-element"); var l = g && g.querySelector("label, legend, .fb-dash-form-element__label"); return l ? U.textOf(l) : ""; },
      submit: 'button[aria-label="Submit application"]', next: 'button[aria-label="Continue to next step"], button[aria-label="Review your application"]' },
    { name: "Indeed", test: /indeed\.com/, submit: 'button[data-testid*="submit" i], button[type=submit]', next: 'button[data-testid*="continue" i]' },
    { name: "SmartRecruiters", test: /smartrecruiters\.com/, submit: 'button[type=submit]' },
    { name: "Virtusa / SuccessFactors", test: /virtusa|successfactors|sapsf/, submit: 'button[type=submit], [id*="submit" i]' },
  ];
  AF.adapter = ADAPTERS.filter(function (a) { return a.test.test(host); })[0] || { name: "", test: /./ };

  var SUBMIT_TEXT = /^(submit|apply|apply now|submit application|send application|finish|complete application|submit your application)\b/i;
  var NEXT_TEXT = /^(next|continue|save (and|&) continue|review|proceed)\b/i;
  var NOT_SUBMIT = /\b(save (for|as) later|cancel|back|previous|sign in|log ?in|upload|attach|add another|remove)\b/i;

  function buttons() {
    return Array.prototype.filter.call(document.querySelectorAll('button, input[type=submit], [role=button], a.button'), function (b) {
      return U.visible(b) && !b.disabled && b.getAttribute("aria-disabled") !== "true";
    });
  }
  function textOf(b) { return U.clean(b.value || b.getAttribute("aria-label") || U.textOf(b)); }

  AF.findButtons = function () {
    var a = AF.adapter, submit = null, next = null;
    if (a.submit) submit = Array.prototype.filter.call(document.querySelectorAll(a.submit), function (b) { return U.visible(b) && SUBMIT_TEXT.test(textOf(b)); })[0] || null;
    if (a.next) next = Array.prototype.filter.call(document.querySelectorAll(a.next), function (b) { return U.visible(b) && NEXT_TEXT.test(textOf(b)); })[0] || null;
    var all = buttons();
    if (!submit) submit = all.filter(function (b) { var t = textOf(b); return SUBMIT_TEXT.test(t) && !NOT_SUBMIT.test(t); })[0]
      || all.filter(function (b) { return (b.type === "submit" || b.getAttribute("type") === "submit") && !NEXT_TEXT.test(textOf(b)) && !NOT_SUBMIT.test(textOf(b)); })[0] || null;
    if (!next) next = all.filter(function (b) { var t = textOf(b); return NEXT_TEXT.test(t) && !SUBMIT_TEXT.test(t); })[0] || null;
    if (submit) U.uid(submit);
    if (next) U.uid(next);
    return { submit: submit, next: next, submitLabel: submit ? textOf(submit) : "", nextLabel: next ? textOf(next) : "" };
  };
})(self.AF = self.AF || {});
