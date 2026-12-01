// ApplyFlow client helpers. CSP-safe: no inline scripts, no eval.
(function () {
  "use strict";

  // Theme: "system" (follows the OS, updates live), "light" or "dark". theme-init.js applied it before paint.
  var themeKey = "applyflow-theme";
  var media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  var THEMES = ["system", "light", "dark"];
  var THEME_ICON = { system: "◐", light: "☀", dark: "☾" };
  function savedTheme() {
    try { return localStorage.getItem(themeKey) || "system"; } catch (_) { return "system"; }
  }
  function applyTheme(choice) {
    if (THEMES.indexOf(choice) === -1) choice = "system";
    var dark = choice === "dark" || (choice === "system" && media && media.matches);
    document.documentElement.classList.toggle("dark", dark);
    document.documentElement.setAttribute("data-theme-choice", choice);
    var next = THEMES[(THEMES.indexOf(choice) + 1) % THEMES.length];
    document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
      var label = "Theme: " + choice.charAt(0).toUpperCase() + choice.slice(1) + " (switch to " + next + ")";
      button.setAttribute("aria-label", label);
      button.setAttribute("title", label);
      var icon = button.querySelector("[data-theme-icon]");
      var text = button.querySelector("[data-theme-label]");
      if (icon) icon.textContent = THEME_ICON[choice];
      if (text) text.textContent = choice.charAt(0).toUpperCase() + choice.slice(1);
    });
  }
  if (media && media.addEventListener) {
    media.addEventListener("change", function () { if (savedTheme() === "system") applyTheme("system"); });
  }

  function onReady(fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  }

  onReady(function () {
    applyTheme(savedTheme());
    document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
      button.addEventListener("click", function () {
        var current = savedTheme();
        var next = THEMES[(THEMES.indexOf(current) + 1) % THEMES.length];
        try { localStorage.setItem(themeKey, next); } catch (_) { /* Theme still works for this page. */ }
        applyTheme(next);
      });
    });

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

    // Dismissible flash messages; success messages fade out on their own after a few seconds.
    document.querySelectorAll("[data-dismiss]").forEach(function (b) {
      b.addEventListener("click", function () { b.closest("[data-flash]").remove(); });
    });
    document.querySelectorAll("[data-flash][data-autohide]").forEach(function (el) {
      window.setTimeout(function () { if (el.isConnected) el.remove(); }, 7000);
    });

    // Repeatable rows (e.g. hiring positions): <div data-repeat="positions"> with a <template data-repeat-template>.
    document.querySelectorAll("[data-repeat]").forEach(function (box) {
      var tpl = box.querySelector("template[data-repeat-template]");
      var list = box.querySelector("[data-repeat-list]");
      var max = parseInt(box.getAttribute("data-repeat-max") || "10", 10);
      function count() { return list.querySelectorAll("[data-repeat-row]").length; }
      function refresh() {
        var n = count();
        box.querySelectorAll("[data-repeat-add]").forEach(function (b) { b.disabled = n >= max; });
        list.querySelectorAll("[data-repeat-remove]").forEach(function (b) { b.disabled = n <= 1; });
      }
      box.addEventListener("click", function (e) {
        var add = e.target.closest && e.target.closest("[data-repeat-add]");
        var remove = e.target.closest && e.target.closest("[data-repeat-remove]");
        if (add && count() < max) {
          list.appendChild(tpl.content.cloneNode(true));
          var inputs = list.querySelectorAll("[data-repeat-row] input");
          if (inputs.length) inputs[inputs.length - 1].focus();
          refresh();
        } else if (remove && count() > 1) {
          remove.closest("[data-repeat-row]").remove();
          refresh();
        }
      });
      refresh();
    });

    // Show/hide dependent fields: <x data-show-when="name=value"> (radio/select name).
    function syncDependents() {
      document.querySelectorAll("[data-show-when]").forEach(function (el) {
        var parts = el.getAttribute("data-show-when").split("=");
        var field = document.querySelector('[name="' + parts[0] + '"]:checked') || document.querySelector('select[name="' + parts[0] + '"]');
        var show = field ? parts[1].split("|").indexOf(field.value) !== -1 : true;
        el.hidden = !show;
        el.querySelectorAll("input, select, textarea").forEach(function (i) { i.disabled = !show; });
      });
    }
    document.addEventListener("change", syncDependents);
    syncDependents();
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
      document.querySelectorAll(target).forEach(function (btn) { btn.disabled = !t.checked; });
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

  // Contextual help: only elements that templates explicitly mark with data-info-tooltip (the "i" buttons placed
  // next to advanced features). Hover, keyboard focus and click/tap all open it; Escape closes it.
  onReady(function () {
    var tooltipId = "applyflow-info-tooltip";
    var tooltip = document.createElement("div");
    tooltip.id = tooltipId;
    tooltip.className = "info-tooltip-popup";
    tooltip.setAttribute("role", "tooltip");
    tooltip.hidden = true;
    document.body.appendChild(tooltip);

    var active = null;
    var hideTimer = 0;
    var positionRule = null;
    function placeTooltip(trigger) {
      var message = trigger.getAttribute("data-info-tooltip");
      if (!message) return;
      window.clearTimeout(hideTimer);
      if (active && active !== trigger) clearActiveAttributes();
      active = trigger;
      tooltip.textContent = message;
      tooltip.hidden = false;
      var describedBy = (trigger.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
      if (describedBy.indexOf(tooltipId) === -1) describedBy.push(tooltipId);
      trigger.setAttribute("aria-describedby", describedBy.join(" "));
      if (trigger.classList.contains("info-icon")) trigger.setAttribute("aria-expanded", "true");
      tooltip.classList.add("info-tooltip-position");
      if (!positionRule) {
        Array.prototype.some.call(document.styleSheets, function (sheet) {
          if (!sheet.href || sheet.href.indexOf("info-tooltips.css") === -1) return false;
          try {
            var rules = sheet.cssRules;
            for (var i = 0; i < rules.length; i++) {
              if (rules[i].selectorText === ".info-tooltip-popup.info-tooltip-position") {
                positionRule = rules[i];
                return true;
              }
            }
          } catch (_) { return false; }
          return false;
        });
      }
      if (positionRule) {
        positionRule.style.left = "8px";
        positionRule.style.top = "8px";
      }
      var rect = trigger.getBoundingClientRect();
      var bounds = tooltip.getBoundingClientRect();
      var left = Math.max(8, Math.min(rect.left + rect.width / 2 - bounds.width / 2, window.innerWidth - bounds.width - 8));
      var top = rect.bottom + 8;
      if (top + bounds.height > window.innerHeight - 8) top = rect.top - bounds.height - 8;
      top = Math.max(8, Math.min(top, window.innerHeight - bounds.height - 8));
      if (positionRule) {
        positionRule.style.left = Math.round(left) + "px";
        positionRule.style.top = Math.round(top) + "px";
      }
    }
    function clearActiveAttributes() {
      if (active) {
        var describedBy = (active.getAttribute("aria-describedby") || "").split(/\s+/).filter(function (id) { return id && id !== tooltipId; });
        if (describedBy.length) active.setAttribute("aria-describedby", describedBy.join(" "));
        else active.removeAttribute("aria-describedby");
        if (active.classList.contains("info-icon")) active.setAttribute("aria-expanded", "false");
      }
    }
    function hideTooltip() {
      window.clearTimeout(hideTimer);
      clearActiveAttributes();
      active = null;
      tooltip.hidden = true;
    }
    function scheduleHide() {
      window.clearTimeout(hideTimer);
      hideTimer = window.setTimeout(hideTooltip, 120);
    }

    document.addEventListener("pointerover", function (event) {
      var trigger = event.target.closest && event.target.closest("[data-info-tooltip]");
      if (trigger) placeTooltip(trigger);
    });
    document.addEventListener("pointerout", function (event) {
      if (event.target.closest && event.target.closest("[data-info-tooltip]")) scheduleHide();
    });
    document.addEventListener("focusin", function (event) {
      var trigger = event.target.closest && event.target.closest("[data-info-tooltip]");
      if (trigger) placeTooltip(trigger);
    });
    document.addEventListener("focusout", function (event) {
      if (event.target.closest && event.target.closest("[data-info-tooltip]")) scheduleHide();
    });
    document.addEventListener("click", function (event) {
      var trigger = event.target.closest && event.target.closest(".info-icon");
      if (!trigger) return;
      event.preventDefault();
      event.stopPropagation();
      placeTooltip(trigger);
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") return hideTooltip();
      var trigger = event.target.closest && event.target.closest(".info-icon");
      if (trigger && (event.key === "Enter" || event.key === " ")) {
        event.preventDefault();
        if (active === trigger && !tooltip.hidden) hideTooltip();
        else placeTooltip(trigger);
      }
    });
    window.addEventListener("resize", function () { if (active) placeTooltip(active); });
    window.addEventListener("scroll", function () { if (active) placeTooltip(active); }, true);
  });
})();
