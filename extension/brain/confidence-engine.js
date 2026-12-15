/* Known -> filled automatically. Suggested -> shown for review, filled only when you accept it.
 * Unknown -> left blank for you. Consent -> only checked after you tick it in the extension. */
(function (AF) {
  "use strict";
  AF.confidence = {
    KNOWN: "known", SUGGESTED: "suggested", UNKNOWN: "unknown", CONSENT: "consent", FILE: "file",
    finalize: function (decision, field) {
      var d = Object.assign({ status: "unknown" }, decision);
      if ((d.status === "known" || d.status === "suggested") && (d.value === undefined || d.value === null || d.value === "")) {
        d.status = "unknown";
      }
      // A choice field must have an option that really matches the answer.
      if ((d.status === "known" || d.status === "suggested") && field.options && field.options.length && field.kind !== "checkbox_group") {
        var idx = AF.matchOption(field.options, d.compare !== undefined ? d.compare : d.value, { numeric: !!d.numeric });
        if (idx < 0) { d.reason = (d.reason ? d.reason + " " : "") + "No option matches “" + d.value + "”."; d.status = "unknown"; d.optionIndex = -1; }
        else { d.optionIndex = idx; d.display = field.options[idx].label; }
      }
      if (d.display === undefined && d.value !== undefined) d.display = Array.isArray(d.value) ? d.value.join(", ") : String(d.value);
      return d;
    },
  };
})(self.AF = self.AF || {});
