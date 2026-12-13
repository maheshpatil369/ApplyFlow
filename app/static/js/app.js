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

  // Installed app (Add to Home Screen): a network-only service worker, so Chrome offers "Install" and offline shows a notice.
  if ("serviceWorker" in navigator && window.isSecureContext) {
    window.addEventListener("load", function () { navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {}); });
  }

  // Phones: tables turn into cards (see .table in input.css). Each cell gets its column name as data-label.
  function labelTables(root) {
    (root || document).querySelectorAll("table.table").forEach(function (table) {
      var heads = [];
      table.querySelectorAll("thead th").forEach(function (th) {
        var span = parseInt(th.getAttribute("colspan") || "1", 10) || 1;
        for (var i = 0; i < span; i++) heads.push((th.textContent || "").trim());
      });
      if (!heads.length) return;
      table.querySelectorAll("tbody tr").forEach(function (tr) {
        var col = 0;
        Array.prototype.forEach.call(tr.children, function (td) {
          if (!td.hasAttribute("data-label")) td.setAttribute("data-label", heads[col] || "");
          col += parseInt(td.getAttribute("colspan") || "1", 10) || 1;
        });
      });
    });
  }
  onReady(function () { labelTables(document); });
  document.addEventListener("htmx:afterSettle", function (e) { labelTables(e.target && e.target.parentNode ? e.target.parentNode : document); });

  // Links to other websites open in a new tab; ApplyFlow's own links stay in the same tab.
  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0) return;
    var a = e.target.closest && e.target.closest("a[href]");
    if (!a || a.hasAttribute("target") || !/^https?:$/.test(a.protocol) || a.origin === location.origin) return;
    a.setAttribute("target", "_blank");
    a.relList.add("noopener", "noreferrer");
  });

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

  // Functions that can veto a submit (return true to block). Registered by features below (e.g. future-only scheduling).
  var submitGuards = [];

  // Confirmation for destructive / irreversible forms: <form data-confirm="...">
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (submitGuards.some(function (guard) { return guard(form); })) {
      e.preventDefault();
      e.stopImmediatePropagation();
      return;
    }
    // A button can carry its own confirmation (e.g. "Remove" next to "Save" in the same form).
    var btnMsg = e.submitter && e.submitter.getAttribute && e.submitter.getAttribute("data-confirm");
    var msg = btnMsg || (form.getAttribute && form.getAttribute("data-confirm"));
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

  // Server-synchronised clock + future-only scheduling.
  // The clock shows the SERVER's time in the configured time zone (what schedules use), corrected for a wrong device clock.
  // Inputs marked data-future-date / data-future-time (in the same form) cannot be set to a past moment.
  onReady(function () {
    var body = document.body;
    var offset = 0;
    var serverNow = parseInt(body.getAttribute("data-server-now") || "", 10);
    if (!isNaN(serverNow)) offset = serverNow - Date.now();
    var TZ = body.getAttribute("data-tz") || "Asia/Kolkata";
    var TZ_LABEL = body.getAttribute("data-tz-label") || "";
    var WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
    var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    var iso = null;
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    function nowMs() { return Date.now() + offset; }
    function zoned(ms) {
      if (!iso) {
        var opts = { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" };
        try { iso = new Intl.DateTimeFormat("en-CA", Object.assign({ timeZone: TZ }, opts)); } catch (_) { iso = new Intl.DateTimeFormat("en-CA", opts); }
      }
      var o = {};
      iso.formatToParts(new Date(ms)).forEach(function (p) { o[p.type] = p.value; });
      var y = +o.year, m = +o.month, d = +o.day, h = (+o.hour) % 24, mi = +o.minute;
      return {
        y: y, m: m, d: d, h: h, mi: mi, s: +o.second,
        date: o.year + "-" + o.month + "-" + o.day,
        time: pad(h) + ":" + pad(mi),
        weekday: WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()],
        month: MONTHS[m - 1]
      };
    }
    function clock12(z) { return (z.h % 12 || 12) + ":" + pad(z.mi) + " " + (z.h < 12 ? "AM" : "PM"); }

    function tickClocks() {
      var z = zoned(nowMs());
      var dateText = z.weekday + ", " + z.d + " " + z.month;
      var timeText = clock12(z);
      document.querySelectorAll("[data-clock]").forEach(function (el) {
        var d = el.querySelector("[data-clock-date]"), t = el.querySelector("[data-clock-time]");
        if (d && d.textContent !== dateText) d.textContent = dateText;
        if (t && t.textContent !== timeText) t.textContent = timeText;
        el.setAttribute("title", dateText + " " + z.y + ", " + (z.h % 12 || 12) + ":" + pad(z.mi) + ":" + pad(z.s) + " " + (z.h < 12 ? "AM" : "PM") + " (" + (TZ_LABEL || TZ) + ")");
      });
    }
    tickClocks();
    window.setInterval(tickClocks, 1000);

    // ---- future-only scheduling
    function nextSlot() { return zoned(Math.ceil((nowMs() + 2 * 60000) / 300000) * 300000); }  // >= 2 min ahead, on a 5-minute mark
    function noteFor(form) {
      var el = form.querySelector("[data-future-note]");
      if (!el) {
        el = document.createElement("p");
        el.setAttribute("data-future-note", "");
        el.className = "help font-medium text-amber-700";
        el.setAttribute("role", "status");
        el.hidden = true;
        var anchor = form.querySelector("[data-future-time]") || form.querySelector("[data-future-date]");
        var host = anchor.closest(".flex") || anchor.parentNode;
        host.parentNode.insertBefore(el, host.nextSibling);
      }
      return el;
    }
    // Returns true when a past value had to be corrected.
    function enforce(form, announce) {
      var dateEl = form.querySelector("[data-future-date]");
      var timeEl = form.querySelector("[data-future-time]");
      if (!dateEl) return false;
      var z = zoned(nowMs());
      dateEl.min = z.date;
      if (timeEl) timeEl.min = dateEl.value === z.date ? z.time : "";
      if (!dateEl.value) return false;                      // empty date = start as soon as the campaign is activated
      var changed = false;
      if (dateEl.value < z.date) { dateEl.value = z.date; changed = true; }
      if (timeEl && dateEl.value === z.date) {
        var earliest = zoned(nowMs() + 60000).time;          // must be later than the current minute
        if (!timeEl.value || timeEl.value < earliest) {
          var slot = nextSlot();
          dateEl.value = slot.date; timeEl.value = slot.time; changed = true;
        }
      }
      if (timeEl) timeEl.min = dateEl.value === z.date ? z.time : "";
      if (changed && announce) {
        var note = noteFor(form);
        note.textContent = "That time has already passed (it is " + clock12(z) + (TZ_LABEL ? " " + TZ_LABEL : "") + " now), so it was moved to the next available time. Check it before saving.";
        note.hidden = false;
      }
      return changed;
    }
    function futureForms() { return Array.prototype.slice.call(document.querySelectorAll("form")).filter(function (f) { return f.querySelector("[data-future-date]"); }); }

    futureForms().forEach(function (form) { enforce(form, true); });
    document.addEventListener("input", function (e) {
      var t = e.target;
      if (t.matches && t.matches("[data-future-date], [data-future-time]")) {
        if (e.isTrusted) t.setAttribute("data-touched", "1");
        var form = t.form; if (form) { var n = form.querySelector("[data-future-note]"); if (n) n.hidden = true; enforce(form, true); }
      }
    });
    document.addEventListener("change", function (e) {
      var t = e.target;
      if (t.matches && t.matches("[data-future-date], [data-future-time]") && t.form) enforce(t.form, true);
    });
    // Keep "minimum" up to date; a default the user never touched follows the current time.
    window.setInterval(function () {
      futureForms().forEach(function (form) {
        var touched = form.querySelector("[data-future-date][data-touched], [data-future-time][data-touched]");
        enforce(form, !!touched);
      });
    }, 20000);
    submitGuards.push(function (form) {
      if (!form.querySelector || !form.querySelector("[data-future-date]")) return false;
      var changed = enforce(form, true);
      if (changed) {
        var note = noteFor(form);
        note.textContent += " Nothing was saved yet.";
        var el = form.querySelector("[data-future-time]") || form.querySelector("[data-future-date]");
        if (el && el.scrollIntoView) el.scrollIntoView({ block: "center" });
      }
      return changed;
    });
  });

  // Pop-up dialogs: <button data-open-dialog="id"> opens <dialog id="id">; [data-close-dialog] or Esc or a click on the
  // backdrop closes it. After HTMX loads content into #quick-send-body, the first [data-autofocus] field is focused.
  onReady(function () {
    var downOnBackdrop = false;
    document.addEventListener("pointerdown", function (e) { downOnBackdrop = !!(e.target.matches && e.target.matches("dialog")); });
    document.addEventListener("click", function (e) {
      var opener = e.target.closest && e.target.closest("[data-open-dialog]");
      if (opener) {
        var dlg = document.getElementById(opener.getAttribute("data-open-dialog"));
        if (dlg && dlg.showModal && !dlg.open) {
          var body = dlg.querySelector("[id$='-body']");
          if (body) body.innerHTML = '<p class="text-sm text-slate-500">Loading…</p>';
          dlg.showModal();
        }
        return;
      }
      var closer = e.target.closest && e.target.closest("[data-close-dialog]");
      if (closer) { var d = closer.closest("dialog"); if (d) d.close(); return; }
      if (downOnBackdrop && e.target.matches && e.target.matches("dialog") && e.target.open) e.target.close();
    });
    document.addEventListener("htmx:afterSwap", function (e) {
      var target = e.detail && e.detail.target;
      if (!target || (target.id !== "quick-send-body" && target.id !== "smart-email-body")) return;
      var first = target.querySelector("[data-autofocus]");
      if (first) first.focus();
      else { var done = target.querySelector("[data-quick-result]"); if (done) { done.setAttribute("tabindex", "-1"); done.focus(); } }
    });
  });

  // Toast notifications for background work: Smart Email research and its send queue. The server keeps the list
  // (GET /notifications); this polls it quickly while something is running and slowly otherwise. Everything from the
  // server is inserted with textContent, never as HTML.
  onReady(function () {
    var stack = document.querySelector("[data-toasts]");
    if (!stack || !window.fetch) return;
    var csrf = "";
    try { csrf = JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRF-Token"] || ""; } catch (_) { csrf = ""; }
    var LABEL = { researching: "Researching", ready: "Draft ready", queued: "In the send queue", sending: "Sending…", sent: "Sent",
      gmail_draft: "Gmail draft created", test_sent: "Test copy sent", saved: "Saved as a draft", cancelled: "Cancelled", error: "Problem" };
    var KIND = { sent: "success", saved: "warning", cancelled: "warning", error: "error" };
    var AUTO_HIDE = { sent: 1, gmail_draft: 1, test_sent: 1, cancelled: 1 };
    var MAX_SHOWN = 5;
    var items = [], fetchedAt = 0, timer = null, ticker = null, nodes = {}, hideAt = {};

    function post(url) {
      return fetch(url, { method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": csrf } }).then(function () { poll(); });
    }
    function el(tag, cls, text) {
      var n = document.createElement(tag);
      if (cls) n.className = cls;
      if (text) n.textContent = text;
      return n;
    }
    function openJob(id) {
      var dlg = document.getElementById("smart-email"), body = document.getElementById("smart-email-body");
      if (!dlg || !body || !window.htmx) return;
      body.textContent = "Loading…";
      if (!dlg.open && dlg.showModal) dlg.showModal();
      window.htmx.ajax("GET", "/smart-email/" + encodeURIComponent(id), { target: "#smart-email-body", swap: "innerHTML" });
    }
    function secondsLeft(it) {
      return it.send_in == null ? null : Math.max(0, Math.round(it.send_in - (Date.now() - fetchedAt) / 1000));
    }
    function ordinal(n) { return n + (n % 10 === 1 && n !== 11 ? "st" : n % 10 === 2 && n !== 12 ? "nd" : n % 10 === 3 && n !== 13 ? "rd" : "th"); }

    function build(it) {
      var t = el("div", "toast");
      t.setAttribute("role", it.status === "error" ? "alert" : "status");
      t.appendChild(el("span", "toast-dot"));
      var body = el("div", "toast-body");
      body.appendChild(el("div", "toast-title", it.title));
      var line = el("div", "toast-text");
      line.appendChild(el("span", "toast-label", LABEL[it.status] || it.status));
      var detail = it.step || it.message;
      if (detail) line.appendChild(document.createTextNode(" · " + detail));
      body.appendChild(line);
      if (it.reasons && it.reasons.length) {
        var ul = el("ul", "toast-reasons");
        it.reasons.forEach(function (r) { ul.appendChild(el("li", "", r)); });
        body.appendChild(ul);
      }
      if (it.status === "queued") {
        body.appendChild(el("div", "toast-meta"));
        var bar = el("progress");
        bar.max = 60;
        body.appendChild(bar);
      }
      var actions = el("div", "toast-actions");
      function act(label, primary, fn) {
        var b = el("button", primary ? "toast-primary" : "", label);
        b.type = "button";
        b.addEventListener("click", function () { b.disabled = true; fn(); });
        actions.appendChild(b);
      }
      function link(label, href) { var a = el("a", "", label); a.href = href; actions.appendChild(a); }
      var id = encodeURIComponent(it.id);
      if (it.status === "ready") act("Review & send", true, function () { openJob(it.id); });
      if (it.status === "queued") {
        act("Send now", true, function () { post("/smart-email/" + id + "/send-now"); });
        act("Cancel", false, function () { post("/smart-email/" + id + "/cancel"); });
      }
      if (it.draft_id && (it.status === "sent" || it.status === "gmail_draft")) link("View email", "/tracking/emails/" + it.draft_id);
      if (it.draft_id && (it.status === "saved" || it.status === "cancelled" || it.status === "test_sent")) link("Open draft", "/drafts/" + it.draft_id);
      if (actions.childNodes.length) body.appendChild(actions);
      t.appendChild(body);
      if (!it.active) {
        var x = el("button", "toast-close", "✕");
        x.type = "button";
        x.setAttribute("aria-label", "Dismiss");
        x.addEventListener("click", function () { dismiss(it.id); });
        t.appendChild(x);
      }
      t.setAttribute("data-kind", KIND[it.status] || "info");
      if (it.active) t.setAttribute("data-active", "");
      return t;
    }

    function dismiss(id) {
      items = items.filter(function (i) { return i.id !== id; });
      render();
      fetch("/notifications/" + encodeURIComponent(id) + "/dismiss", { method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": csrf } });
    }

    function render() {
      var shown = items.slice(0, MAX_SHOWN), keep = {}, expired = [];
      shown.forEach(function (it, idx) {
        var key = it.id + "|" + it.status + "|" + it.step + "|" + it.message + "|" + it.queue_pos;
        var n = nodes[it.id];
        if (!n || n.key !== key) {
          var fresh = build(it);
          if (n) stack.replaceChild(fresh, n.node); else stack.appendChild(fresh);
          n = nodes[it.id] = { node: fresh, key: key };
        }
        if (stack.childNodes[idx] !== n.node) stack.insertBefore(n.node, stack.childNodes[idx] || null);
        keep[it.id] = 1;
        if (it.status === "queued") {
          var left = secondsLeft(it), meta = n.node.querySelector(".toast-meta"), bar = n.node.querySelector("progress");
          if (meta) meta.textContent = (left > 0 ? "Sends in " + left + "s" : "Sending shortly") + " · " + ordinal(it.queue_pos || 1) + " in queue · to " + it.to;
          if (bar) bar.value = Math.max(0, 60 - left);
        }
        if (AUTO_HIDE[it.status] && !hideAt[it.id]) hideAt[it.id] = Date.now() + 15000;
        if (hideAt[it.id] && Date.now() > hideAt[it.id]) expired.push(it.id);
      });
      Object.keys(nodes).forEach(function (id) {
        if (!keep[id]) { if (nodes[id].node.parentNode) stack.removeChild(nodes[id].node); delete nodes[id]; }
      });
      var more = stack.querySelector(".toast-more");
      if (items.length > MAX_SHOWN) {
        if (!more) { more = el("div", "toast-more"); stack.appendChild(more); }
        more.textContent = "+" + (items.length - MAX_SHOWN) + " more";
      } else if (more) stack.removeChild(more);
      expired.forEach(dismiss);
    }

    function schedule() {
      window.clearTimeout(timer);
      var busy = items.some(function (i) { return i.active; });
      timer = window.setTimeout(poll, document.hidden ? 30000 : busy ? 1500 : 15000);
      var ticking = items.some(function (i) { return i.status === "queued" || AUTO_HIDE[i.status]; });
      if (ticking && !ticker) ticker = window.setInterval(render, 1000);
      if (!ticking && ticker) { window.clearInterval(ticker); ticker = null; }
    }

    function poll() {
      fetch("/notifications", { credentials: "same-origin", headers: { Accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (data && data.items) { items = data.items; fetchedAt = Date.now(); render(); }
          schedule();
        })
        .catch(schedule);
    }

    // Anything the Smart Email dialog does (start, queue, rewrite) shows up in the toasts right away.
    document.addEventListener("htmx:afterRequest", function (e) {
      var path = e.detail && e.detail.requestConfig && e.detail.requestConfig.path;
      if (path && path.indexOf("/smart-email") === 0 && e.detail.requestConfig.verb !== "get") poll();
    });
    document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });
    poll();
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
      var host = (el.closest && el.closest("dialog[open]")) || document.body;
      if (popup.parentNode !== host) host.appendChild(popup);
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
        e.preventDefault();  // closes the suggestions only, not the dialog around them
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

  // Global copy buttons: <button data-copy="text"> or <button data-copy-target="#element-id">.
  // Text is copied with the Clipboard API (falling back to a hidden textarea) and confirmed with a short toast;
  // the page never navigates.
  window.quickToast = function (text, ok) { quickToast(text, ok); };
  function quickToast(text, ok) {
    var stack = document.querySelector("[data-toasts]");
    if (!stack) return;
    var t = document.createElement("div");
    t.className = "toast";
    t.setAttribute("role", "status");
    var dot = document.createElement("span"); dot.className = "toast-dot"; t.appendChild(dot);
    var body = document.createElement("div"); body.className = "toast-body";
    var title = document.createElement("div"); title.className = "toast-title"; title.textContent = text; body.appendChild(title);
    t.appendChild(body);
    t.setAttribute("data-kind", ok === false ? "error" : "success");
    stack.appendChild(t);
    setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 2200);
  }
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    return new Promise(function (resolve, reject) {
      var ta = document.createElement("textarea");
      ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy") ? resolve() : reject(new Error("copy failed")); } catch (err) { reject(err); }
      document.body.removeChild(ta);
    });
  }
  document.addEventListener("click", function (e) {
    var btn = e.target.closest && e.target.closest("[data-copy], [data-copy-target]");
    if (!btn) return;
    e.preventDefault();
    var text = btn.getAttribute("data-copy");
    if (text === null) {
      var src = document.querySelector(btn.getAttribute("data-copy-target"));
      text = src ? ("value" in src && src.value !== undefined ? src.value : src.textContent) : "";
    }
    if (!text) { quickToast("Nothing to copy", false); return; }
    copyText(text).then(function () {
      quickToast(btn.getAttribute("data-copy-label") || "Copied to clipboard");
      var old = btn.getAttribute("aria-label");
      btn.setAttribute("data-copied", "1");
      setTimeout(function () { btn.removeAttribute("data-copied"); if (old) btn.setAttribute("aria-label", old); }, 1500);
    }, function () { quickToast("Couldn't copy. Select the text and press Ctrl+C.", false); });
  });

  // Character / word counters for message editors: <textarea data-counter="#out" data-limit="300">.
  function updateCounter(ta) {
    var out = document.querySelector(ta.getAttribute("data-counter"));
    if (!out) return;
    var v = ta.value, limit = parseInt(ta.getAttribute("data-limit") || "0", 10);
    var words = v.trim() ? v.trim().split(/\s+/).length : 0;
    out.textContent = v.length + (limit ? " / " + limit : "") + " characters · " + words + " word" + (words === 1 ? "" : "s");
    out.classList.toggle("text-red-700", !!limit && v.length > limit);
  }
  document.addEventListener("input", function (e) {
    if (e.target.matches && e.target.matches("textarea[data-counter]")) updateCounter(e.target);
  });
  document.addEventListener("click", function (e) {
    var btn = e.target.closest && e.target.closest("[data-clear-target]");
    if (!btn) return;
    e.preventDefault();
    var ta = document.querySelector(btn.getAttribute("data-clear-target"));
    if (ta) { ta.value = ""; ta.focus(); if (ta.matches("[data-counter]")) updateCounter(ta); }
  });
  onReady(function () { document.querySelectorAll("textarea[data-counter]").forEach(updateCounter); });

  // Company picker: searches /companies/lookup (or the offline copy) and fills the form from the chosen company.
  onReady(function () {
    document.querySelectorAll("[data-company-picker]").forEach(function (box) {
      var form = box.closest("form");
      var input = box.querySelector("[data-picker-input]");
      var list = box.querySelector("[data-picker-results]");
      var card = box.querySelector("[data-picker-card]");
      var hidden = form.querySelector("[data-picker-id]");
      var timer = null, items = [], active = -1, picked = input.value;
      function esc(t) { var d = document.createElement("div"); d.textContent = t == null ? "" : String(t); return d.innerHTML; }
      function close() { list.classList.add("hidden"); input.setAttribute("aria-expanded", "false"); active = -1; }
      function choose(c) {
        input.value = c.name; picked = c.name; hidden.value = c.id || "";
        form.querySelectorAll("[data-picker-fill]").forEach(function (f) {
          var v = c[f.getAttribute("data-picker-fill")];
          if (v && !f.value) f.value = v;
        });
        var bits = [c.city, c.industry, c.company_type].filter(Boolean).map(esc).join(" · ");
        card.innerHTML = "<strong>" + esc(c.name) + "</strong>" + (bits ? " · " + bits : "") +
          (c.careers_url ? ' · <a target="_blank" rel="noopener noreferrer" href="' + esc(c.careers_url) + '">careers ↗</a>' : "") +
          (c.required_skills ? "<br>Skills: " + esc(c.required_skills.slice(0, 200)) : "");
        card.classList.remove("hidden");
        close();
      }
      function draw() {
        if (!items.length) { list.innerHTML = '<li class="px-3 py-2 text-sm text-slate-500">No match — a new company will be added.</li>'; }
        else list.innerHTML = items.map(function (c, i) {
          return '<li role="option" id="pk-' + i + '" data-i="' + i + '" aria-selected="' + (i === active) + '" class="cursor-pointer px-3 py-2 text-sm ' +
            (i === active ? "bg-brand-50 dark:bg-slate-800" : "") + '"><span class="font-medium">' + esc(c.name) + '</span><span class="block truncate text-xs text-slate-500">' +
            esc([c.city, c.industry, c.company_type].filter(Boolean).join(" · ")) + "</span></li>";
        }).join("");
        list.classList.remove("hidden"); input.setAttribute("aria-expanded", "true");
        if (active >= 0) input.setAttribute("aria-activedescendant", "pk-" + active); else input.removeAttribute("aria-activedescendant");
      }
      function search() {
        var q = input.value.trim();
        if (q.length < 1) { close(); return; }
        var local = window.ApplyFlowOffline && !navigator.onLine ? window.ApplyFlowOffline.searchCompanies(q) : null;
        var p = local || fetch("/companies/lookup?q=" + encodeURIComponent(q), { credentials: "same-origin" })
          .then(function (r) { return r.ok ? r.json() : { results: [] }; }).then(function (d) { return d.results || []; })
          .catch(function () { return window.ApplyFlowOffline ? window.ApplyFlowOffline.searchCompanies(q) : []; });
        Promise.resolve(p).then(function (res) { if (input.value.trim() === q) { items = res.slice(0, 12); active = -1; draw(); } });
      }
      input.addEventListener("input", function () {
        if (input.value !== picked) { hidden.value = ""; card.classList.add("hidden"); }
        clearTimeout(timer); timer = setTimeout(search, 180);
      });
      input.addEventListener("keydown", function (e) {
        if (list.classList.contains("hidden")) return;
        if (e.key === "ArrowDown") { active = Math.min(items.length - 1, active + 1); draw(); e.preventDefault(); }
        else if (e.key === "ArrowUp") { active = Math.max(0, active - 1); draw(); e.preventDefault(); }
        else if (e.key === "Enter" && active >= 0) { choose(items[active]); e.preventDefault(); }
        else if (e.key === "Escape") close();
      });
      list.addEventListener("mousedown", function (e) {
        var li = e.target.closest("[data-i]"); if (li) { e.preventDefault(); choose(items[+li.getAttribute("data-i")]); }
      });
      input.addEventListener("blur", function () { setTimeout(close, 120); });
    });
  });

  // ---------------------------------------------------------------- navigation & stability
  // 1) Unsaved form text survives Back/Forward, reloads and failed saves (sessionStorage: this tab only, never sent anywhere).
  // 2) A POST form can't be submitted twice while the first request is still running (no duplicate records or emails).
  // 3) A page restored from the back/forward cache is reloaded so it never shows stale data.
  // 4) Background (htmx) request failures show a clear message instead of failing silently.
  (function () {
    var DRAFT_FIELDS = "textarea, select, input:not([type]), input[type=text], input[type=email], input[type=url], input[type=search], " +
      "input[type=date], input[type=time], input[type=number], input[type=tel]";
    function postForms() {
      return Array.prototype.filter.call(document.forms, function (f) {
        return (f.getAttribute("method") || "").toLowerCase() === "post" && !f.hasAttribute("data-no-draft") && f.getAttribute("action") !== "/logout";
      });
    }
    function keyOf(form) {
      var forms = postForms();
      return "afdraft:" + location.pathname + location.search + "|" + (form.getAttribute("action") || "") + "|" + forms.filter(function (f) {
        return (f.getAttribute("action") || "") === (form.getAttribute("action") || "");
      }).indexOf(form);
    }
    function fields(form) {
      return Array.prototype.filter.call(form.querySelectorAll(DRAFT_FIELDS), function (el) {
        return el.name && el.name !== "csrf_token" && !el.disabled && !el.hasAttribute("data-no-draft") && !/password/i.test(el.name);
      });
    }
    function isDefault(el) {
      if (el.tagName === "SELECT") return Array.prototype.every.call(el.options, function (o) { return o.selected === o.defaultSelected; });
      return el.value === el.defaultValue;
    }
    function store(k, v) { try { if (v) sessionStorage.setItem(k, JSON.stringify(v)); else sessionStorage.removeItem(k); } catch (e) { /* storage full or blocked */ } }
    function read(k) { try { return JSON.parse(sessionStorage.getItem(k) || "null"); } catch (e) { return null; } }
    function snapshot(form) {
      var out = {}, any = false;
      fields(form).forEach(function (el) { if (!isDefault(el)) { out[el.name + "#" + fields(form).filter(function (x) { return x.name === el.name; }).indexOf(el)] = el.value; any = true; } });
      return any ? { at: Date.now(), values: out } : null;
    }
    function restore(form, draft) {
      if (!draft || !draft.values || Date.now() - draft.at > 24 * 3600 * 1000) return false;
      var used = false;
      fields(form).forEach(function (el) {
        var k = el.name + "#" + fields(form).filter(function (x) { return x.name === el.name; }).indexOf(el);
        if (Object.prototype.hasOwnProperty.call(draft.values, k) && isDefault(el) && el.value !== draft.values[k]) {
          el.value = draft.values[k]; used = true;
          el.dispatchEvent(new Event("input", { bubbles: true }));
        }
      });
      return used;
    }
    var saveTimer = null;
    function onEdit(e) {
      var form = e.target && e.target.form;
      if (!form || postForms().indexOf(form) < 0) return;
      clearTimeout(saveTimer);
      saveTimer = setTimeout(function () { store(keyOf(form), snapshot(form)); }, 250);
    }
    document.addEventListener("input", onEdit);
    document.addEventListener("change", onEdit);

    // Bubble phase: runs after confirmations and offline checks, so it only sees submits that really go ahead.
    document.addEventListener("submit", function (e) {
      var form = e.target;
      if (e.defaultPrevented || (form.getAttribute("method") || "").toLowerCase() !== "post" || form.hasAttribute("hx-post")) return;
      if (form._afSubmitting && Date.now() - form._afSubmitting < 15000) { e.preventDefault(); return; }
      form._afSubmitting = Date.now();
      form.setAttribute("aria-busy", "true");
      if (postForms().indexOf(form) >= 0) {
        var k = keyOf(form);
        store("afpending:" + location.pathname, { key: k, draft: snapshot(form) || read(k) });
        store(k, null);
      }
    });

    function restoreAll() {
      var failed = !!document.querySelector("[data-flash].alert-error, [data-flash].alert-warning");
      var pending = read("afpending:" + location.pathname);
      if (pending) {
        // The page we came back to after submitting: keep the text only if the save failed.
        store("afpending:" + location.pathname, null);
        if (failed && pending.draft) store(pending.key, pending.draft);
      }
      var restored = 0;
      postForms().forEach(function (form) {
        form._afSubmitting = 0; form.removeAttribute("aria-busy");
        if (restore(form, read(keyOf(form)))) restored++;
      });
      if (restored && window.quickToast) window.quickToast("Restored your unsaved changes on this page.", true);
    }
    onReady(restoreAll);

    window.addEventListener("pageshow", function (e) {
      if (!e.persisted) return;
      // Back/Forward cache: unsaved text is in sessionStorage, so a fresh load loses nothing and shows current data.
      postForms().forEach(function (form) { var d = snapshot(form); if (d) store(keyOf(form), d); });
      location.reload();
    });

    document.addEventListener("htmx:responseError", function (e) {
      var st = e.detail && e.detail.xhr ? e.detail.xhr.status : 0;
      var msg = st === 401 ? "Your session ended — sign in again." : st === 403 ? "This page is out of date. Reload it and try again." :
        st === 429 ? "Too many requests — wait a moment and try again." : "Something went wrong (" + st + "). Nothing was changed; try again.";
      if (window.quickToast) window.quickToast(msg, false);
    });
    document.addEventListener("htmx:sendError", function () {
      if (window.ApplyFlowOffline) window.ApplyFlowOffline.ping();
      if (window.quickToast) window.quickToast(navigator.onLine ? "Couldn't reach ApplyFlow. Check your connection and try again." : "You're offline — this needs a connection.", false);
    });
    document.addEventListener("htmx:timeout", function () { if (window.quickToast) window.quickToast("The request took too long. Try again.", false); });
  })();
})();
