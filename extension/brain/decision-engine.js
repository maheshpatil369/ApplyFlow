/* Decides the answer for one classified field. Trust order:
 *  1. profile (name, email, phone, links, education, skills, locations, work modes)
 *  2. saved Auto Apply preferences (address, experience, salary, notice period, authorisation...)
 *  3. resume facts (parsed skills)
 *  4. your answer rules (Yes / No / text / Ask me)
 *  5. context suggestions (shown for review only)
 *  6. otherwise: unknown — left for you. Nothing is invented. */
(function (AF) {
  "use strict";
  var U = AF.utils, C = AF.confidence;

  function known(value, source, extra) { return Object.assign({ status: C.KNOWN, value: value, source: source }, extra || {}); }
  function suggest(value, source, reason, extra) { return Object.assign({ status: C.SUGGESTED, value: value, source: source, reason: reason }, extra || {}); }
  function unknown(reason) { return { status: C.UNKNOWN, reason: reason }; }
  function has(v) { return v !== undefined && v !== null && v !== "" && !(Array.isArray(v) && !v.length); }

  var RULE_FOR = { relocate: "relocate", available_immediately: "available_immediately", authorized: "legally_authorized",
    sponsorship: "requires_sponsorship", remote_ok: "remote_ok", onsite_ok: "onsite_ok", shifts_ok: "shifts_ok", travel_ok: "travel_ok",
    prior_experience: "prior_experience", worked_here_before: "worked_here_before", background_check: "background_check" };
  var SETTING_FOR = { relocate: "willing_to_relocate", available_immediately: "available_immediately", authorized: "legally_authorized",
    sponsorship: "requires_sponsorship", salary_negotiable: "salary_negotiable" };

  function ruleAnswer(data, key) {
    var r = (data.rules || []).filter(function (x) { return x.key === key; })[0];
    if (!r || r.answer === "ask") return null;
    if (r.answer === "text") return r.text ? known(r.text, "your answer rule") : null;
    return known(r.answer, "your answer rule");
  }

  // Notice-period style values: "Immediate", "15 days", "1 month" -> days
  function days(label) {
    var t = U.norm(label);
    if (/immediate|^0\b|none|no notice/.test(t)) return 0;
    var n = parseFloat((t.match(/\d+(\.\d+)?/) || [])[0]);
    if (isNaN(n)) return null;
    return /month/.test(t) ? n * 30 : /week/.test(t) ? n * 7 : n;
  }

  // Countries (with common aliases) an authorisation question can be about. Only real names count, so phrases like
  // "in the future" are never mistaken for a country.
  var COUNTRIES = {
    "india": ["india"], "united states": ["united states", "united states of america", "usa", "u.s.", "u.s.a.", "us", "america"],
    "united kingdom": ["united kingdom", "uk", "u.k.", "great britain", "britain", "england"], "canada": ["canada"],
    "australia": ["australia"], "germany": ["germany"], "france": ["france"], "netherlands": ["netherlands", "holland"],
    "ireland": ["ireland"], "singapore": ["singapore"], "united arab emirates": ["united arab emirates", "uae", "dubai"],
    "european union": ["european union", "eu", "europe", "eea"], "japan": ["japan"], "new zealand": ["new zealand"],
    "switzerland": ["switzerland"], "sweden": ["sweden"], "spain": ["spain"], "poland": ["poland"], "israel": ["israel"],
  };
  var EU = ["germany", "france", "netherlands", "ireland", "sweden", "spain", "poland"];
  function countryOf(text) {
    var t = " " + U.norm(text).replace(/[?,()]/g, " ") + " ", found = "";
    Object.keys(COUNTRIES).forEach(function (c) {
      if (!found && COUNTRIES[c].some(function (a) { return t.indexOf(" " + a + " ") >= 0 || t.indexOf(" the " + a + " ") >= 0; })) found = c;
    });
    return found;
  }
  function mentionedCountry(text) { return countryOf(text); }
  // True when the country asked about is the one your authorisation is saved for (an EU country also counts for "EU").
  function sameCountry(asked, mine) {
    var m = countryOf(mine) || U.norm(mine);
    return asked === m || (asked === "european union" && EU.indexOf(m) >= 0);
  }

  function yesNo(v, source) { return v === "yes" || v === "no" ? known(v, source) : null; }

  function dateFor(field, iso) {
    if (!iso) return "";
    if (field.inputType === "date") return iso;
    var p = U.norm(field.placeholder), y = iso.slice(0, 4), m = iso.slice(5, 7), d = iso.slice(8, 10);
    if (/dd.?mm.?yyyy/.test(p)) return d + "/" + m + "/" + y;
    if (/mm.?dd.?yyyy/.test(p)) return m + "/" + d + "/" + y;
    return null; // unknown format: suggest only
  }

  AF.decide = function (cls, field, data, page) {
    var p = data.profile || {}, s = data.settings || {}, facts = data.resume_facts || {};
    var key = cls.key;
    if (!key) return unknown("Not recognised. Answer it yourself, or add an answer rule on the Auto Apply page.");
    if (key.indexOf("rule:") === 0) return ruleAnswer(data, key.slice(5)) || unknown("Your rule for this question is “Ask me”.");
    switch (key) {
      case "eeo": return unknown("Personal/diversity question — always left for you.");
      case "aadhaar": return unknown("Identity numbers are never stored or filled by the extension.");
      case "consent": return { status: C.CONSENT, reason: "Needs your explicit agreement." };
      case "how_heard": case "referrer": return unknown("Only you know this.");
      case "cover_letter": return field.kind === "file" ? unknown("Attach a cover letter yourself if you have one.") : unknown("Write this yourself (or use Message Studio in ApplyFlow).");
      case "resume": return { status: C.FILE };
      case "first_name": return has(p.first_name) ? known(p.first_name, "profile") : unknown("Name not set.");
      case "last_name": return has(p.last_name) ? known(p.last_name, "profile") : unknown("Last name not set.");
      case "middle_name": return has(p.middle_name) ? known(p.middle_name, "profile") : unknown("No middle name saved.");
      case "full_name": return has(p.full_name) ? known(p.full_name, "profile") : unknown("Name not set.");
      case "email": return has(p.email) ? known(p.email, "profile") : unknown("Email not set.");
      case "phone": return has(p.phone) ? known(p.phone, "profile") : unknown("Phone not set.");
      case "linkedin": return has(p.linkedin_url) ? known(p.linkedin_url, "profile") : unknown("LinkedIn not set.");
      case "github": return has(p.github_url) ? known(p.github_url, "profile") : unknown("GitHub not set.");
      case "portfolio": return has(p.portfolio_url) ? known(p.portfolio_url, "profile") : has(p.github_url) ? suggest(p.github_url, "profile", "No portfolio saved; your GitHub.") : unknown("Portfolio not set.");
      case "address": return has(s.address_line) ? known(s.address_line, "Auto Apply") : unknown("Address not set.");
      case "city": return has(s.city) ? known(s.city, "Auto Apply") : has(p.preferred_locations) ? suggest(p.preferred_locations[0], "profile", "Your first preferred location (not your saved city).") : unknown("City not set.");
      case "state": return has(s.state) ? known(s.state, "Auto Apply") : unknown("State not set.");
      case "pin": return has(s.pin_code) ? known(s.pin_code, "Auto Apply") : unknown("PIN code not set.");
      case "country": return has(p.country) ? known(p.country, "profile") : unknown("Country not set.");
      case "dob": {
        if (!has(s.date_of_birth)) return unknown("Date of birth not set.");
        var dv = dateFor(field, s.date_of_birth);
        return dv ? known(dv, "Auto Apply") : suggest(s.date_of_birth, "Auto Apply", "Check the date format the form expects.");
      }
      case "start_date": {
        if (has(s.earliest_start_date)) { var sd = dateFor(field, s.earliest_start_date); return sd ? known(sd, "Auto Apply") : suggest(s.earliest_start_date, "Auto Apply", "Check the date format."); }
        if (s.available_immediately === "yes" || s.notice_period_days === 0) {
          var today = new Date(); var iso = new Date(today.getTime() - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
          return suggest(dateFor(field, iso) || iso, "Auto Apply", "You're available immediately, so today.");
        }
        return unknown("Earliest start date not set.");
      }
      case "current_company": return has(s.current_company) ? known(s.current_company, "Auto Apply") : unknown("Current company not set.");
      case "current_title": return has(s.current_designation) ? known(s.current_designation, "Auto Apply") : unknown("Current designation not set.");
      case "employment_status": return has(s.employment_status) ? known(s.employment_status, "Auto Apply") : unknown("Employment status not set.");
      case "experience_type": return has(s.experience_type) ? known(s.experience_type, "Auto Apply") : unknown("Fresher/experienced not set.");
      case "total_experience": case "relevant_experience": {
        var k = key === "total_experience" ? "total_experience_years" : "relevant_experience_years";
        if (has(s[k])) return known(Number(s[k]), "Auto Apply", { numeric: true });
        if (s.experience_type === "Fresher") return known(0, "Auto Apply (fresher)", { numeric: true });
        if (key === "relevant_experience" && has(s.total_experience_years)) return suggest(Number(s.total_experience_years), "Auto Apply", "Your total experience.", { numeric: true });
        return unknown("Experience not set.");
      }
      case "prior_experience": {
        var r = ruleAnswer(data, "prior_experience"); if (r) return r;
        if (has(s.total_experience_years) && Number(s.total_experience_years) > 0) return known("yes", "Auto Apply");
        if (s.experience_type === "Fresher") return suggest("no", "Auto Apply", "You're a fresher — say yes if internships count.");
        return unknown("Not sure whether you have work experience.");
      }
      case "degree": return has(s.degree) ? known(s.degree, "Auto Apply") : has(p.education) ? suggest(p.education, "profile", "From your education summary.") : unknown("Degree not set.");
      case "university": return has(s.university) ? known(s.university, "Auto Apply") : unknown("University not set.");
      case "graduation_year": return has(p.graduation_year) ? known(String(p.graduation_year), "profile", { numeric: true }) : unknown("Graduation year not set.");
      case "cgpa": return has(s.cgpa) ? known(s.cgpa, "Auto Apply") : unknown("CGPA not set.");
      case "skills":
        if (field.kind === "checkbox_group" || field.kind === "multiselect") return { status: C.KNOWN, value: p.skills || [], source: "profile + resume", list: true };
        return has(p.profile_skills) ? known(p.profile_skills.join(", "), "profile") : has(p.skills) ? suggest(p.skills.slice(0, 15).join(", "), "resume", "Skills found in your resume.") : unknown("No skills saved.");
      case "current_salary": case "expected_salary": return AF.salary.decide(key, field, s);
      case "salary_negotiable": return yesNo(s.salary_negotiable, "Auto Apply") || unknown("Not set.");
      case "notice_period": {
        if (!has(s.notice_period_days)) return s.available_immediately === "yes" ? known(0, "Auto Apply", { notice: true }) : unknown("Notice period not set.");
        var nd = Number(s.notice_period_days);
        if (field.options && field.options.length) {
          var best = -1, bestDiff = Infinity;
          field.options.forEach(function (o, i) { var dd = days(o.label); if (dd !== null && Math.abs(dd - nd) < bestDiff) { bestDiff = Math.abs(dd - nd); best = i; } });
          if (best >= 0 && bestDiff <= 7) return known(field.options[best].label, "Auto Apply");
          return unknown("No option close to " + nd + " days.");
        }
        var t = U.norm(field.label + " " + field.placeholder);
        if (/month/.test(t) && !/day/.test(t)) return known(Math.round(nd / 30 * 10) / 10, "Auto Apply", { numeric: true });
        if (/week/.test(t) && !/day/.test(t)) return known(Math.round(nd / 7 * 10) / 10, "Auto Apply", { numeric: true });
        return known(field.inputType === "number" || /day/.test(t) ? nd : (nd === 0 ? "Immediate" : nd + " days"), "Auto Apply", { numeric: field.inputType === "number" });
      }
      case "authorized": case "sponsorship": case "auth_category": {
        var asked = mentionedCountry(field.label), mineC = U.norm(s.work_auth_country || "");
        if (asked && mineC && !sameCountry(asked, s.work_auth_country)) return unknown("Asks about " + asked + "; your authorisation is saved for " + s.work_auth_country + ".");
        if (asked && !mineC) return unknown("Set your work-authorisation country first.");
        if (key === "auth_category") return has(s.work_auth_category) ? known(s.work_auth_category, "Auto Apply") : unknown("Not set — never guessed.");
        return yesNo(s[SETTING_FOR[key]], "Auto Apply") || ruleAnswer(data, RULE_FOR[key]) || unknown("Not set — never guessed.");
      }
      case "relocate": case "available_immediately":
        if (key === "available_immediately" && s.notice_period_days === 0) return known("yes", "Auto Apply");
        return yesNo(s[SETTING_FOR[key]], "Auto Apply") || ruleAnswer(data, RULE_FOR[key]) || unknown("Your answer is “Ask me”.");
      case "remote_ok": case "onsite_ok": {
        var rr = ruleAnswer(data, RULE_FOR[key]); if (rr) return rr;
        var mode = key === "remote_ok" ? "remote" : "onsite", modes = p.work_modes || [];
        if (modes.indexOf(mode) >= 0) return known("yes", "profile work modes");
        if (modes.length) return suggest("no", "profile work modes", mode + " isn't in your work modes.");
        return unknown("Work modes not set.");
      }
      case "shifts_ok": case "travel_ok": case "worked_here_before": case "background_check":
        return ruleAnswer(data, RULE_FOR[key]) || unknown("Your answer is “Ask me”.");
      case "work_mode": return has(p.work_modes) ? known(p.work_modes, "profile", { list: true, labels: { onsite: ["on-site", "onsite", "office", "in office"], remote: ["remote", "work from home"], hybrid: ["hybrid"] } }) : unknown("Work modes not set.");
      case "job_type": return has(s.job_types) ? known(s.job_types, "Auto Apply", { list: true }) : unknown("Job types not set.");
      case "employment_type": return has(s.employment_types) ? known(s.employment_types, "Auto Apply", { list: true }) : unknown("Not set.");
      case "preferred_location": return has(p.preferred_locations) ? known(field.options && field.options.length ? p.preferred_locations : p.preferred_locations.join(", "), "profile", { list: !!(field.options && field.options.length) }) : unknown("Preferred locations not set.");
      default: return unknown("Not recognised.");
    }
  };

  // Lists (skills, work modes, locations, job types) against options: which options to select.
  AF.decideList = function (field, decision) {
    var picks = [];
    (decision.value || []).forEach(function (v) {
      var alts = [v].concat((decision.labels && decision.labels[v]) || []);
      for (var i = 0; i < alts.length; i++) {
        var idx = AF.matchOption(field.options, alts[i]);
        if (idx >= 0) { if (picks.indexOf(idx) < 0) picks.push(idx); break; }
      }
    });
    return picks;
  };
})(self.AF = self.AF || {});
