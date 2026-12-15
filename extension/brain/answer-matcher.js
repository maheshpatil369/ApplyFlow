/* Picks the option that matches an answer: yes/no wording, numbers and ranges ("1-3 years", "5-8 LPA"), countries,
 * free text. Returns the option index or -1 (no reliable match). */
(function (AF) {
  "use strict";
  var U = AF.utils, M = AF.mapping;

  var COUNTRY = { india: ["in", "ind", "bharat"], "united states": ["us", "usa", "united states of america", "america"],
    "united kingdom": ["uk", "gb", "great britain", "england"], "united arab emirates": ["uae"] };

  function isPlaceholder(label) { return /^(select|choose|please select|--|none selected|pick)/.test(U.norm(label)) || !U.norm(label); }

  AF.yesNo = function (label) {
    var t = U.norm(label);
    if (!t) return null;
    var isNo = M.NO.some(function (n) { return t === n || t.indexOf(n + " ") === 0 || t.indexOf(n + ",") === 0; });
    if (isNo) return "no";
    var isYes = M.YES.some(function (y) { return t === y || t.indexOf(y + " ") === 0 || t.indexOf(y + ",") === 0; });
    return isYes ? "yes" : null;
  };

  // "0-1 years" -> [0,1]; "5+ years" -> [5,Inf]; "less than 2" -> [0,2); "₹5-8 LPA" -> [500000,800000] with unit
  AF.parseRange = function (label) {
    var t = U.norm(label).replace(/,/g, "");
    var mult = /\b(lpa|lakhs?|lacs?)\b/.test(t) ? 100000 : /\b(crore|cr)\b/.test(t) ? 10000000 : /\d\s?k\b/.test(t) ? 1000 : 1;
    var nums = (t.match(/\d+(\.\d+)?/g) || []).map(Number);
    if (!nums.length) return /\b(fresher|no experience|none)\b/.test(t) ? [0, 0] : null;
    if (/\b(less than|under|below|upto|up to|<)\b/.test(t) || /^</.test(t)) return [0, nums[0] * mult - 1e-9];
    if (/\+|\b(more than|above|over|at least|or more|and above)\b/.test(t)) return [nums[0] * mult, Infinity];
    if (nums.length >= 2) return [nums[0] * mult, nums[1] * mult];
    return [nums[0] * mult, nums[0] * mult];
  };

  AF.matchOption = function (options, answer, opts) {
    opts = opts || {};
    var list = options.map(function (o, i) { return { i: i, label: U.norm(o.label || o.value), raw: o }; })
      .filter(function (o) { return !isPlaceholder(o.raw.label || o.raw.value); });
    if (!list.length || answer == null || answer === "") return -1;
    var a = U.norm(answer);
    // yes / no
    if (a === "yes" || a === "no") {
      var hit = list.filter(function (o) { return AF.yesNo(o.raw.label) === a; });
      return hit.length === 1 ? hit[0].i : -1;
    }
    // numbers: pick the range that contains it
    if (opts.numeric || typeof answer === "number") {
      var n = Number(answer);
      if (!isNaN(n)) {
        var inRange = list.filter(function (o) { var r = AF.parseRange(o.raw.label); return r && n >= r[0] && n <= r[1]; });
        if (inRange.length === 1) return inRange[0].i;
        var exactNum = list.filter(function (o) { var r = AF.parseRange(o.raw.label); return r && r[0] === n && r[1] === n; });
        if (exactNum.length === 1) return exactNum[0].i;
        if (inRange.length > 1) return inRange[0].i;
      }
    }
    // exact, then whole-word containment either way, then country aliases
    var exact = list.filter(function (o) { return o.label === a || U.norm(o.raw.value) === a; });
    if (exact.length) return exact[0].i;
    var aliases = [a].concat(COUNTRY[a] || []);
    Object.keys(COUNTRY).forEach(function (k) { if (COUNTRY[k].indexOf(a) >= 0) aliases.push(k); });
    var exactAlias = list.filter(function (o) { return aliases.indexOf(o.label) >= 0; });
    if (exactAlias.length) return exactAlias[0].i;
    var re = new RegExp("(^|\\b)" + a.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(\\b|$)");
    var contains = list.filter(function (o) { return re.test(o.label); });
    if (contains.length === 1) return contains[0].i;
    var within = list.filter(function (o) { return o.label.length > 2 && new RegExp("\\b" + o.label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\b").test(a); });
    if (within.length === 1) return within[0].i;
    if (contains.length > 1) return contains.sort(function (x, y) { return x.label.length - y.label.length; })[0].i;
    return -1;
  };
})(self.AF = self.AF || {});
