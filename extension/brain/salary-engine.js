/* Salary questions: current vs expected, monthly vs annual, lakhs (LPA), currency. Uses only the figures you saved.
 * Monthly <-> annual is converted (x12); currencies are never converted (the answer is left for you instead). */
(function (AF) {
  "use strict";
  var U = AF.utils;
  var CUR = [["INR", /₹|\binr\b|\brs\.?\b|\brupees?\b|\blpa\b|\blakhs?\b|\bctc\b/], ["USD", /\$|\busd\b|\bdollars?\b/], ["EUR", /€|\beur\b|\beuros?\b/],
    ["GBP", /£|\bgbp\b|\bpounds?\b/], ["SGD", /\bsgd\b/], ["AED", /\baed\b|\bdirhams?\b/], ["CAD", /\bcad\b/], ["AUD", /\baud\b/]];

  function describe(field) {
    var t = U.norm([field.label, field.placeholder, field.context, (field.options || []).map(function (o) { return o.label; }).join(" ")].join(" "));
    var period = /\b(per month|monthly|a month|\/ ?month|p\.?m\.?|pm|stipend)\b/.test(t) ? "monthly"
      : /\b(per annum|annual|annually|yearly|per year|a year|\/ ?year|p\.?a\.?|lpa|ctc|package)\b/.test(t) ? "annual" : "";
    var lakhs = /\b(lpa|lakhs?|lacs?|in lakh)\b/.test(t);
    var currency = ""; for (var i = 0; i < CUR.length; i++) if (CUR[i][1].test(t)) { currency = CUR[i][0]; break; }
    return { period: period, lakhs: lakhs, currency: currency };
  }

  function round(n) { return Math.round(n * 100) / 100; }

  AF.salary = {
    describe: describe,
    decide: function (key, field, s) {
      s = s || {};
      var d = describe(field), mine = s.salary_currency || "INR", myPeriod = s.salary_period || "annual";
      var amount, status = "known", reasons = [];
      if (key === "current_salary") {
        if (s.current_salary === undefined || s.current_salary === "") return { status: "unknown", reason: "Current salary not set in Auto Apply." };
        amount = Number(s.current_salary);
        reasons.push("your current salary");
      } else {
        var pref = s.expected_salary_preferred, lo = s.expected_salary_min, hi = s.expected_salary_max;
        if (pref !== undefined && pref !== "") { amount = Number(pref); reasons.push("your preferred expected salary"); }
        else if (lo !== undefined && lo !== "" && field.options && field.options.length) {
          amount = Number(lo); status = "suggested"; reasons.push("no preferred figure; matched your minimum");
        } else return { status: "unknown", reason: "Expected salary not set in Auto Apply." };
      }
      if (d.currency && d.currency !== mine) {
        return { status: "unknown", reason: "The form asks in " + d.currency + "; your figures are in " + mine + " (currencies are not converted)." };
      }
      var period = d.period;
      if (!period) { period = myPeriod; if (amount > 0) { status = "suggested"; reasons.push("the form doesn't say monthly or annual; used your " + myPeriod + " figure"); } }
      if (period !== myPeriod) { amount = period === "monthly" ? amount / 12 : amount * 12; reasons.push("converted to " + period); }
      var value = d.lakhs && !(field.options && field.options.length) ? round(amount / 100000) : Math.round(amount);
      if (d.lakhs && !(field.options && field.options.length)) reasons.push("in lakhs");
      return { status: status, value: value, numeric: true, compare: Math.round(amount), reason: "From " + reasons.join(", ") + "." };
    },
  };
})(self.AF = self.AF || {});
