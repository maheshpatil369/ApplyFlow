// A React-like application: inputs keep a "value tracker" like React does, so a plain `input.value = x` from page
// scripts is ignored. Only real input events with a changed value update the app state. Two steps + in-page success.
(function () {
  var state = {}, step = 1, app = document.getElementById("app");
  var protoDesc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");

  function controlled(input, name) {
    var tracker = input.value;
    Object.defineProperty(input, "value", {
      configurable: true,
      get: function () { return protoDesc.get.call(this); },
      set: function (v) { tracker = String(v); protoDesc.set.call(this, v); },
    });
    input.addEventListener("input", function () {
      if (protoDesc.get.call(input) === tracker) return; // React: no change seen -> no onChange
      tracker = protoDesc.get.call(input);
      state[name] = tracker;
    });
  }
  function field(id, label, inner) {
    return '<div data-automation-id="formField-' + id + '"><label for="' + id + '">' + label + '</label>' + inner + "</div>";
  }
  function dropdown(id, label, options) {
    return field(id, label, '<button type="button" id="' + id + '" aria-haspopup="listbox" data-options="' + options.join("|") + '">Select One</button>');
  }
  function openList(btn) {
    closeLists();
    var ul = document.createElement("ul"); ul.setAttribute("role", "listbox"); ul.className = "portal";
    btn.dataset.options.split("|").forEach(function (o) {
      var li = document.createElement("li"); li.setAttribute("role", "option"); li.textContent = o;
      li.addEventListener("click", function () { state[btn.id] = o; btn.textContent = o; btn.setAttribute("aria-expanded", "false"); closeLists(); });
      ul.appendChild(li);
    });
    var r = btn.getBoundingClientRect(); ul.style.left = r.left + "px"; ul.style.top = (r.bottom + window.scrollY) + "px";
    document.body.appendChild(ul); btn.setAttribute("aria-expanded", "true");
  }
  function closeLists() { document.querySelectorAll("ul.portal").forEach(function (u) { u.remove(); }); }
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeLists(); });

  function render() {
    if (step === 1) {
      app.innerHTML = "<h2>My Information</h2>" +
        field("legalName--firstName", "Given Name(s)*", '<input id="legalName--firstName" autocomplete="given-name" aria-required="true">') +
        field("legalName--lastName", "Family Name*", '<input id="legalName--lastName" autocomplete="family-name" aria-required="true">') +
        field("email", "Email Address*", '<input id="email" type="email" aria-required="true">') +
        dropdown("country", "Country*", ["India", "United States", "Germany"]) +
        field("dob", "Date of Birth", '<input id="dob" type="date">') +
        '<div data-automation-id="formField-relocate"><span id="rel-q">Would you be open to relocation?</span><div role="radiogroup" aria-labelledby="rel-q">' +
        '<label><input type="radio" name="relocate" value="Yes"> Yes</label><label><input type="radio" name="relocate" value="No"> No</label></div></div>' +
        '<button type="button" data-automation-id="bottom-navigation-next-button">Next</button>';
      ["legalName--firstName", "legalName--lastName", "email", "dob"].forEach(function (id) { controlled(document.getElementById(id), id); });
    } else {
      app.innerHTML = "<h2>Application Questions</h2>" +
        field("yoe", "Total years of experience*", '<select id="yoe" aria-required="true"><option value="">Select One</option><option>0-1 years</option><option>1-3 years</option><option>3-5 years</option><option>5+ years</option></select>') +
        field("salary", "Expected salary (per month, INR)", '<input id="salary" type="number">') +
        field("locs", "Preferred work locations", '<select id="locs" multiple><option>Pune</option><option>Bengaluru</option><option>Hyderabad</option><option>Chennai</option></select>') +
        '<div data-automation-id="formField-shift"><span id="sh-q">Are you comfortable working in shifts?</span><div role="radiogroup" aria-labelledby="sh-q">' +
        '<label><input type="radio" name="shift" value="Yes"> Yes</label><label><input type="radio" name="shift" value="No"> No</label></div></div>' +
        '<button type="button" data-automation-id="bottom-navigation-next-button">Submit</button>';
      controlled(document.getElementById("salary"), "salary");
    }
    document.querySelectorAll("[aria-haspopup=listbox]").forEach(function (b) { b.addEventListener("click", function () { openList(b); }); });
    document.querySelectorAll("input[type=radio]").forEach(function (r) { r.addEventListener("change", function () { state[r.name] = r.value; }); });
    document.querySelectorAll("select").forEach(function (s) { s.addEventListener("change", function () {
      state[s.id] = s.multiple ? Array.prototype.filter.call(s.options, function (o) { return o.selected; }).map(function (o) { return o.value; }) : s.value; }); });
    document.querySelector("[data-automation-id=bottom-navigation-next-button]").addEventListener("click", next);
  }
  function error(msg) { var p = document.getElementById("err") || document.createElement("p"); p.id = "err"; p.setAttribute("role", "alert"); p.textContent = msg; app.appendChild(p); }
  function next() {
    if (step === 1) {
      if (!state["legalName--firstName"] || !state["legalName--lastName"] || !state.email || !state.country) return error("Fill in the required fields (the app state is empty).");
      step = 2; render(); return;
    }
    if (!state.yoe) return error("Total years of experience is required.");
    fetch("/submit-json", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(state) }).then(function () {
      app.innerHTML = "";
      var d = document.getElementById("done"); d.hidden = false;
      d.textContent = "Your application has been submitted. Reference number: WD-777123";
    });
  }
  render();
})();
