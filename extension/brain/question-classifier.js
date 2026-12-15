/* Question classifier: what is this field asking? Uses the question text first, then autocomplete/name/id/placeholder,
 * then your own answer rules (their question and phrasings). Returns {key, score, via}. */
(function (AF) {
  "use strict";
  var U = AF.utils, M = AF.mapping;

  function humanize(s) { return U.norm(String(s || "").replace(/([a-z])([A-Z])/g, "$1 $2").replace(/[_\-[\].]+/g, " ")); }

  function matchKeys(text) {
    if (!text) return null;
    for (var i = 0; i < M.KEYS.length; i++) {
      var pats = M.KEYS[i][1];
      for (var j = 0; j < pats.length; j++) if (pats[j].test(text)) return M.KEYS[i][0];
    }
    return null;
  }

  function words(s) { return U.norm(s).split(" ").filter(function (w) { return w.length > 2 && STOP.indexOf(w) < 0; }); }
  var STOP = ["are", "you", "the", "your", "for", "and", "with", "have", "this", "that", "will", "can", "any", "our", "please", "what", "do", "does", "would", "be", "to", "of", "in", "if", "is"];

  // Similarity between a question and one of your rules: shared meaningful words, or a phrasing contained in it.
  function ruleScore(text, rule) {
    var t = U.norm(text);
    var best = 0;
    [rule.question].concat(rule.patterns || []).forEach(function (p) {
      var np = U.norm(p);
      if (np && t.indexOf(np) >= 0) best = Math.max(best, 0.95);
      var a = words(np), b = words(t);
      if (!a.length || !b.length) return;
      var shared = a.filter(function (w) { return b.indexOf(w) >= 0 || b.some(function (x) { return x.slice(0, 5) === w.slice(0, 5) && w.length > 4; }); }).length;
      best = Math.max(best, shared / a.length * 0.9);
    });
    return best;
  }

  AF.classify = function (field, rules) {
    var label = U.norm(field.label);
    // 1. the question text
    var key = matchKeys(label);
    if (key) return { key: key, score: 0.95, via: "question" };
    // 2. your own answer rules (custom questions)
    var bestRule = null, bestScore = 0;
    (rules || []).forEach(function (r) {
      var s = ruleScore(field.label + " " + (field.context || ""), r);
      if (s > bestScore) { bestScore = s; bestRule = r; }
    });
    if (bestRule && bestScore >= 0.75) return { key: "rule:" + bestRule.key, score: bestScore, via: "rule", rule: bestRule };
    // 3. autocomplete attribute
    var ac = String(field.autocomplete || "").toLowerCase().split(/\s+/).pop();
    if (M.AUTOCOMPLETE[ac]) return { key: M.AUTOCOMPLETE[ac], score: 0.9, via: "autocomplete" };
    // 4. name / id / placeholder
    var hints = [field.placeholder, humanize(field.name), humanize(field.id)];
    for (var i = 0; i < hints.length; i++) {
      key = matchKeys(U.norm(hints[i]));
      if (key) return { key: key, score: 0.7 - i * 0.05, via: i === 0 ? "placeholder" : "attribute" };
    }
    // 5. nearby context (section heading etc.)
    key = matchKeys(U.norm(field.context));
    if (key) return { key: key, score: 0.55, via: "context" };
    if (field.kind === "file") return { key: "resume", score: 0.5, via: "file" };
    return { key: null, score: 0, via: "none" };
  };
})(self.AF = self.AF || {});
