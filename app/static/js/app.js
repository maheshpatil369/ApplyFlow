// ApplyFlow client helpers. CSP-safe: no inline scripts, no eval.
(function () {
  "use strict";

  function onReady(fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  }

  onReady(function () {
    // Mobile sidebar toggle
    var sidebar = document.getElementById("sidebar");
    var backdrop = document.getElementById("sidebar-backdrop");
    function setOpen(open) {
      if (!sidebar) return;
      sidebar.classList.toggle("-translate-x-full", !open);
      if (backdrop) backdrop.classList.toggle("hidden", !open);
      document.querySelectorAll("[data-toggle-sidebar]").forEach(function (b) {
        b.setAttribute("aria-expanded", open ? "true" : "false");
      });
    }
    document.querySelectorAll("[data-toggle-sidebar]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setOpen(sidebar.classList.contains("-translate-x-full"));
      });
    });
    if (backdrop) backdrop.addEventListener("click", function () { setOpen(false); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") setOpen(false); });

    // Dismissible flash messages
    document.querySelectorAll("[data-dismiss]").forEach(function (b) {
      b.addEventListener("click", function () { b.closest("[data-flash]").remove(); });
    });
  });

  // Confirmation for destructive / irreversible forms: <form data-confirm="...">
  document.addEventListener("submit", function (e) {
    var form = e.target;
    var msg = form.getAttribute && form.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
    // Prevent double submit on send buttons
    if (!e.defaultPrevented && form.hasAttribute && form.hasAttribute("data-once")) {
      form.querySelectorAll("button[type=submit]").forEach(function (b) {
        b.disabled = true;
        b.textContent = b.getAttribute("data-busy") || "Working…";
      });
    }
  }, true);

  // Select-all checkboxes: <input type=checkbox data-select-all="name">
  document.addEventListener("change", function (e) {
    var t = e.target;
    var name = t.getAttribute && t.getAttribute("data-select-all");
    if (name) {
      document.querySelectorAll('input[type=checkbox][name="' + name + '"]:not(:disabled)').forEach(function (c) {
        c.checked = t.checked;
      });
    }
    // Enable a submit button only when a checkbox is ticked: data-enables="#btn"
    var target = t.getAttribute && t.getAttribute("data-enables");
    if (target) {
      var btn = document.querySelector(target);
      if (btn) btn.disabled = !t.checked;
    }
  });

  // Live word counter: <textarea data-wordcount="#counter">
  document.addEventListener("input", function (e) {
    var t = e.target;
    var sel = t.getAttribute && t.getAttribute("data-wordcount");
    if (sel) {
      var n = (t.value.match(/\b[\w'’-]+\b/g) || []).length;
      var el = document.querySelector(sel);
      if (el) el.textContent = n + " words";
    }
  });
})();
