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

  // Typing suggestions: <input data-suggest="sg-positions"> reads its options from <datalist id="sg-positions">.
  // Add data-suggest-multi="comma" (or "space") for fields holding several values; the word at the cursor is completed.
  // At most 8 matches are shown. Arrow keys move, Enter/Tab accept, Esc closes. Works for dynamically added inputs.
  onReady(function () {
    var MAX = 8;
    var popup = document.createElement("ul");
    popup.id = "applyflow-suggest";
    popup.className = "suggest-popup suggest-position";
    popup.setAttribute("role", "listbox");
    popup.hidden = true;
    document.body.appendChild(popup);

    var field = null, items = [], index = -1, token = null, positionRule = null;

    function sepFor(mode) { return mode === "space" ? /[\s,;]/ : /[,;\n]/; }
    function poolFor(el) {
      var list = document.getElementById(el.getAttribute("data-suggest"));
      return list ? Array.prototype.map.call(list.options, function (o) { return o.value; }) : [];
    }
    function tokenAt(el) {
      var mode = el.getAttribute("data-suggest-multi");
      var value = el.value;
      if (!mode) return { start: 0, end: value.length, query: value.trim(), others: [] };
      var caret = el.selectionStart == null ? value.length : el.selectionStart;
      var sep = sepFor(mode), start = caret, end = caret;
      while (start > 0 && !sep.test(value.charAt(start - 1))) start--;
      while (end < value.length && !sep.test(value.charAt(end))) end++;
      var lead = value.slice(start, end).match(/^\s*/)[0].length;
      var others = value.slice(0, start).concat(" , ", value.slice(end)).split(mode === "space" ? /[\s,;]+/ : /[,;\n]+/)
        .map(function (x) { return x.trim().toLowerCase(); }).filter(Boolean);
      return { start: Math.min(start + lead, end), end: end, query: value.slice(start + lead, caret).trim(), others: others };
    }
    function escapeRegExp(t) { return t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }
    function rank(item, q) {
      var low = item.toLowerCase();
      if (low === q) return -1;
      if (low.indexOf(q) === 0) return 1;
      if (new RegExp("(^|[\\s/\\-.(@_])" + escapeRegExp(q)).test(low)) return 2;
      return low.indexOf(q) > 0 ? 3 : -1;
    }
    function findRule() {
      if (positionRule) return positionRule;
      Array.prototype.some.call(document.styleSheets, function (sheet) {
        if (!sheet.href || sheet.href.indexOf("suggest.css") === -1) return false;
        try {
          for (var i = 0; i < sheet.cssRules.length; i++) {
            if (sheet.cssRules[i].selectorText === ".suggest-popup.suggest-position") { positionRule = sheet.cssRules[i]; return true; }
          }
        } catch (_) { return false; }
        return false;
      });
      return positionRule;
    }
    function place() {
      if (!field) return;
      var r = field.getBoundingClientRect();
      var width = Math.min(Math.max(r.width, 240), window.innerWidth - 16);
      var left = Math.max(8, Math.min(r.left, window.innerWidth - width - 8));
      var top = r.bottom + 4;
      var h = popup.offsetHeight;
      if (top + h > window.innerHeight - 8 && r.top - h - 4 > 8) top = r.top - h - 4;
      var rule = findRule(), target = rule ? rule.style : popup.style;
      target.left = Math.round(left) + "px";
      target.top = Math.round(top) + "px";
      target.width = Math.round(width) + "px";
    }
    function close() {
      popup.hidden = true;
      if (field) { field.setAttribute("aria-expanded", "false"); field.removeAttribute("aria-activedescendant"); }
      index = -1;
    }
    function setActive(i) {
      index = i;
      Array.prototype.forEach.call(popup.children, function (li, n) {
        li.setAttribute("aria-selected", n === i ? "true" : "false");
        if (n === i) { field.setAttribute("aria-activedescendant", li.id); li.scrollIntoView({ block: "nearest" }); }
      });
    }
    function show(el, force) {
      var tok = tokenAt(el), q = tok.query.toLowerCase();
      if (!q && !force) return close();
      var ranked = [];
      poolFor(el).forEach(function (item, n) {
        var r = q ? rank(item, q) : 1;
        if (r > 0 && tok.others.indexOf(item.toLowerCase()) === -1) ranked.push({ item: item, r: r, n: n });
      });
      ranked.sort(function (a, b) { return a.r - b.r || a.n - b.n; });
      items = ranked.slice(0, MAX).map(function (x) { return x.item; });
      if (!items.length) return close();
      field = el; token = tok;
      el.setAttribute("role", "combobox");
      el.setAttribute("aria-autocomplete", "list");
      el.setAttribute("aria-controls", popup.id);
      el.setAttribute("autocomplete", "off");
      popup.textContent = "";
      items.forEach(function (item, n) {
        var li = document.createElement("li");
        li.id = "suggest-opt-" + n;
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", "false");
        li.setAttribute("data-i", String(n));
        var at = q ? item.toLowerCase().indexOf(q) : -1;
        if (at >= 0) {
          li.appendChild(document.createTextNode(item.slice(0, at)));
          var strong = document.createElement("strong");
          strong.textContent = item.slice(at, at + q.length);
          li.appendChild(strong);
          li.appendChild(document.createTextNode(item.slice(at + q.length)));
        } else li.textContent = item;
        popup.appendChild(li);
      });
      popup.hidden = false;
      el.setAttribute("aria-expanded", "true");
      index = -1;
      place();
    }
    function choose(i) {
      if (!field || i < 0 || i >= items.length) return;
      var el = field, value = el.value, text = items[i], multi = el.getAttribute("data-suggest-multi");
      var rest = value.slice(token.end);
      var suffix = multi && !/^[,;\n]/.test(rest) ? ", " : "";
      el.value = value.slice(0, token.start) + text + suffix + rest.replace(/^[ \t]+(?=[,;])/, "");
      var caret = token.start + text.length + suffix.length;
      try { el.setSelectionRange(caret, caret); } catch (_) { /* not supported for some input types */ }
      close();
      el.dispatchEvent(new Event("change", { bubbles: true }));
      el.focus();
    }

    document.addEventListener("input", function (e) {
      if (e.target.matches && e.target.matches("[data-suggest]")) show(e.target, false);
    });
    document.addEventListener("keydown", function (e) {
      var t = e.target;
      if (!(t.matches && t.matches("[data-suggest]"))) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (popup.hidden || field !== t) { show(t, true); if (!popup.hidden) setActive(0); }
        else setActive((index + 1) % items.length);
      } else if (e.key === "ArrowUp" && !popup.hidden) {
        e.preventDefault();
        setActive((index - 1 + items.length) % items.length);
      } else if ((e.key === "Enter" || e.key === "Tab") && !popup.hidden && index >= 0) {
        e.preventDefault();
        choose(index);
      } else if (e.key === "Escape" && !popup.hidden) {
        e.stopPropagation();
        close();
      }
    }, true);
    document.addEventListener("focusout", function (e) {
      if (e.target === field) window.setTimeout(function () { if (document.activeElement !== field) close(); }, 150);
    });
    popup.addEventListener("pointerdown", function (e) {
      var li = e.target.closest && e.target.closest("li");
      if (li) { e.preventDefault(); choose(parseInt(li.getAttribute("data-i"), 10)); }
    });
    window.addEventListener("resize", function () { if (!popup.hidden) place(); });
    window.addEventListener("scroll", function (e) { if (!popup.hidden && e.target !== popup) place(); }, true);
  });
})();
