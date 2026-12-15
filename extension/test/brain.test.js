// Unit tests for the decision brain (no browser needed):  node extension/test/brain.test.js
"use strict";
const path = require("path");
const assert = require("assert");
globalThis.self = globalThis;
const root = path.join(__dirname, "..");
["utils/form-utils.js", "utils/field-mapping.js", "brain/question-classifier.js", "brain/answer-matcher.js",
  "brain/salary-engine.js", "brain/confidence-engine.js", "brain/decision-engine.js"].forEach((f) => require(path.join(root, f)));
const AF = globalThis.AF;

// A made-up test profile in the shape /api/ext/profile returns.
const data = {
  profile: { full_name: "Test Person", first_name: "Test", last_name: "Person", email: "test@example.com", skills: ["Python", "React"],
    preferred_locations: ["Pune", "Bengaluru"], work_modes: ["hybrid"], country: "India" },
  settings: { city: "Pune", legally_authorized: "yes", requires_sponsorship: "no", work_auth_country: "India", willing_to_relocate: "yes",
    current_salary: 600000, expected_salary_preferred: 1000000, salary_currency: "INR", salary_period: "annual", notice_period_days: 30 },
  resume_facts: {}, rules: [
    { key: "shifts_ok", question: "Are you comfortable working in shifts?", patterns: [], answer: "ask", text: "" },
    { key: "custom_licence", question: "Do you have a valid driving licence?", patterns: ["driving license"], answer: "yes", text: "" },
  ],
};
const YN = [{ label: "Yes", value: "1" }, { label: "No", value: "0" }];
function decide(label, extra = {}) {
  const field = { label, placeholder: "", kind: "text", options: [], ...extra };
  const cls = AF.classify(field, data.rules);
  return { key: cls.key, ...AF.decide(cls, field, data, {}) };
}
let n = 0;
function t(name, fn) { fn(); n++; console.log("ok -", name); }

t("'in the future' is not read as a country", () => {
  const d = decide("Will you now or in the future require visa sponsorship?", { kind: "radio", options: YN });
  assert.strictEqual(d.key, "sponsorship"); assert.strictEqual(d.status, "known"); assert.strictEqual(d.value, "no");
});
t("authorisation for your own country is answered", () => {
  const d = decide("Are you legally authorized to work in India?", { kind: "select", options: YN });
  assert.strictEqual(d.status, "known"); assert.strictEqual(d.value, "yes");
});
t("authorisation for another country is never guessed", () => {
  for (const q of ["Are you legally authorized to work in the United States?", "Do you have the right to work in the UK?"]) {
    assert.strictEqual(decide(q, { kind: "select", options: YN }).status, "unknown", q);
  }
});
t("relocation paraphrases map to one preference", () => {
  for (const q of ["Are you willing to relocate?", "Would you be open to relocation?", "Can you relocate if required?"]) {
    const d = decide(q, { kind: "radio", options: YN }); assert.strictEqual(d.key, "relocate", q); assert.strictEqual(d.value, "yes", q);
  }
});
t("location questions: preferred vs current vs work mode", () => {
  assert.strictEqual(decide("Preferred work locations").key, "preferred_location");
  assert.strictEqual(decide("Preferred location").key, "preferred_location");
  assert.strictEqual(decide("Current Location (City)").key, "city");
  assert.strictEqual(decide("Work location preference (Remote/Hybrid/Onsite)").key, "work_mode");
});
t("'Ask me' rules and personal questions stay unknown", () => {
  assert.strictEqual(decide("Are you comfortable working in shifts?", { kind: "radio", options: YN }).status, "unknown");
  assert.strictEqual(decide("Gender", { kind: "select", options: [{ label: "Male" }, { label: "Female" }] }).status, "unknown");
  assert.strictEqual(decide("Date of Birth", { inputType: "date" }).status, "unknown");
});
t("custom answer rules are used", () => {
  assert.strictEqual(decide("Do you have a valid driving licence?", { kind: "select", options: YN }).value, "yes");
});
t("salary: current and expected are never mixed up", () => {
  const cur = decide("Current CTC (per annum, INR)"), exp = decide("Expected CTC (in LPA)");
  assert.strictEqual(cur.key, "current_salary"); assert.strictEqual(exp.key, "expected_salary");
  assert.notStrictEqual(String(cur.value), String(exp.value));
  assert.ok(!String(exp.value).includes("600000"));
});
console.log(`\n${n} passed`);
