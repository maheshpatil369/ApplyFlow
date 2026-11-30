// ApplyFlow client helpers. CSP-safe: no inline scripts, no eval.
(function () {
  "use strict";

  // Apply the saved theme as soon as this deferred script runs to avoid a
  // light-theme flash on navigation. The preference is shared across pages.
  var themeKey = "applyflow-theme";
  function savedTheme() {
    try { return localStorage.getItem(themeKey); } catch (_) { return null; }
  }
  function applyTheme(theme) {
    var dark = theme === "dark";
    document.documentElement.classList.toggle("dark", dark);
    document.documentElement.style.colorScheme = dark ? "dark" : "light";
    document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
      var label = dark ? "Switch to light mode" : "Switch to dark mode";
      button.setAttribute("aria-label", label);
      button.setAttribute("title", label);
      var icon = button.querySelector("[data-theme-icon]");
      var text = button.querySelector("[data-theme-label]");
      if (icon) icon.textContent = dark ? "☀" : "☾";
      if (text) text.textContent = dark ? "Light mode" : "Dark mode";
    });
  }
  applyTheme(savedTheme() === "dark" ? "dark" : "light");

  function onReady(fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  }

  onReady(function () {
    document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
      button.addEventListener("click", function () {
        var next = document.documentElement.classList.contains("dark") ? "light" : "dark";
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

  // Shared, viewport-aware help tooltips. The same enhancement covers full-page
  // renders and content inserted later by HTMX without changing form behavior.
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
    var fieldHelp = {
      q: "Type a name, company, or email to narrow this list. Clear the search to see all records.",
      filter: "Choose which records to show. This changes the current list, not the saved records.",
      send_mode: "Choose whether approvals create Gmail drafts, send only to your own address, or send to the listed recipient.",
      daily_send_cap: "Set the maximum number of live emails ApplyFlow may send in one local day.",
      recontact_cooldown_days: "Choose how long ApplyFlow waits before allowing another initial email to the same contact.",
      max_followups_per_application: "Limit how many follow-up emails can be sent for one application.",
      followup_default_days: "Set the suggested wait before a follow-up becomes due. You still review and approve each message.",
      include_opt_out_line: "Add an opt-out sentence to generated email messages.",
      role_tags: "Choose the kinds of roles this resume is suited for. ApplyFlow uses these tags when recommending a resume.",
      contact_id: "Choose a contact for this application. An unverified contact can have a draft, but cannot be sent to until its public source is recorded.",
      template_id: "Choose the saved email template to start from. You can review and edit the draft before approval.",
      source_url: "Enter the public page that shows where this information came from.",
      published_confirmed: "Confirm that this email address is publicly listed for recruitment at the source URL. This records provenance; it does not send a confirmation email.",
      provenance_confirmed: "Confirm that the imported contact addresses are publicly listed at their source URLs. Addresses without a source URL remain unverified.",
      terms_ack: "Confirm that you reviewed the source's terms before adding it. ApplyFlow uses the source according to its published access rules.",
      resume_id: "Choose a resume to attach to this application email. Review the selected file in the preview before approving.",
      attach_resume: "Choose whether to include the selected resume as an email attachment.",
      confirm_reviewed: "Confirm that you reviewed the recipient, message, and attachment. The approval applies only to the previewed version.",
      live_ack: "Confirm that you understand Live mode sends approved messages to their real recipients.",
      scope: "Choose which records to remove. Deletion is permanent, so check the selection before continuing.",
      file: "Choose a file from your device. ApplyFlow checks the file type and size before importing or storing it.",
      code: "Enter the current one-time code from your authenticator app.",
      status: "Choose the current status for this application or record.",
      discovery_hour: "Choose the local hour when the daily job discovery run should begin.",
      kind: "Choose what type of data the uploaded file contains.",
      adapter_type: "Choose the job-board or feed format that matches the source you are adding."
    };
    var buttonHelp = {
      "run discovery now": "Check the enabled job sources now and add matching openings to Job Discovery.",
      "connect gmail": "Start Google's authorization flow so ApplyFlow can use the Gmail permissions shown on the next screen.",
      "disconnect": "Remove the saved Gmail connection and request token revocation. This does not delete application history.",
      "sync now": "Check Gmail for replies and delivery problems linked to tracked applications.",
      "full resync": "Recheck tracked Gmail conversations from the beginning of the supported sync window.",
      "save": "Save the changes in this form to your ApplyFlow account.",
      "save profile": "Save your profile details. ApplyFlow uses them to personalize job matching and email drafts.",
      "save sending settings": "Save the sending limits and approval mode used for future drafts.",
      "approve & send": "Send this reviewed message to its real recipient through Gmail.",
      "approve & send test to myself": "Send a test copy only to your connected Gmail address.",
      "approve & create gmail draft": "Create this reviewed message in Gmail Drafts. It will not be sent by ApplyFlow.",
      "restore": "Replace the current application data with the selected backup. Confirm the backup before continuing.",
      "delete permanently": "Permanently remove the selected data from ApplyFlow.",
      "upload": "Upload the selected file so you can review it before committing the import.",
      "add source": "Save this job source. ApplyFlow will use it for scheduled discovery when it is enabled.",
      "add contact": "Save this contact. It can only receive an email after its public source has been recorded.",
      "create": "Create this record and open it for review.",
      "cancel": "Leave this form without submitting its changes.",
      "log out": "End this session on this device.",
      "sign out all sessions": "Revoke all active ApplyFlow sessions, including this one.",
      "set up totp": "Start setting up an authenticator app as an additional sign-in check.",
      "confirm": "Confirm the code or action shown in this form.",
      "review": "Open the draft preview and check its recipient, contents, and attachments.",
      "export csv": "Download the visible data as a CSV spreadsheet.",
      "export xlsx": "Download the visible data as an Excel workbook.",
      "download backup (.zip)": "Download a backup archive of your application data and resume files.",
      "delete": "Delete this item from ApplyFlow. Check the confirmation before proceeding."
    };
    var sectionHelp = {
      overview: "See today's matching jobs, application activity, and items that need your attention.",
      "job discovery": "Review openings collected from the job sources you configured. ApplyFlow shows why a job matched.",
      "job applications": "Track application status, notes, contact details, and follow-up timing in one place.",
      "contact import": "Add and manage recruiter contacts or import contact and job data for review.",
      "resume library": "Store private PDF resumes and review the skills and role tags extracted from each file.",
      "email studio": "Prepare application messages from templates and review each draft before approval.",
      "sending queue": "Review email drafts waiting for your approval and see the current sending mode.",
      "follow-up manager": "Find eligible follow-ups and prepare them as individual drafts for review.",
      "tracking & history": "Review Gmail sync results, replies, bounces, and recorded email activity.",
      analytics: "Summarize job discovery and application activity recorded in ApplyFlow.",
      sources: "Add, pause, and monitor the job boards and feeds used for discovery.",
      "settings & security": "Manage your profile, job preferences, sending behavior, Gmail connection, and account security.",
      profile: "Your personal details are used in application drafts and your account profile.",
      preferences: "Set the roles, locations, skills, and filters ApplyFlow uses to score job openings.",
      sending: "Choose how approved drafts are handled and set safeguards for live email.",
      gmail: "Connect or disconnect the Gmail account used for approved sending and optional sync.",
      security: "Change your password, configure two-step verification, and revoke sessions.",
      "data & privacy": "Export, back up, restore, or delete data stored by ApplyFlow.",
      audit: "Review recorded security and data-management events for this account."
    };

    function cleanText(node) {
      if (!node) return "";
      var copy = node.cloneNode(true);
      copy.querySelectorAll("input, .info-icon, svg, button").forEach(function (n) { n.remove(); });
      return (copy.textContent || "").replace(/\s+/g, " ").trim();
    }
    function labelFor(control) {
      if (control.id) {
        var explicit = document.querySelector('label[for="' + CSS.escape(control.id) + '"]');
        if (explicit) return explicit;
      }
      return control.closest("label");
    }
    function sectionFor(node) {
      var section = node.closest("section");
      if (!section) section = node.closest("form");
      var heading = section && section.querySelector("h1, h2, h3, legend");
      return heading ? cleanText(heading).toLowerCase() : "this form";
    }
    function fieldDescription(control) {
      var key = control.name || control.id || "";
      if (fieldHelp[key]) return fieldHelp[key];
      var label = cleanText(labelFor(control)) || control.getAttribute("aria-label") || control.placeholder || key.replace(/[_-]+/g, " ") || "this field";
      var help = control.closest("div") && control.closest("div").querySelector(":scope > .help");
      var helperText = cleanText(help);
      var type = (control.type || control.tagName).toLowerCase();
      if (type === "checkbox" || type === "radio") return "Turn this option on or off: " + label + ". " + (helperText || "ApplyFlow uses your choice when it processes this form.");
      if (type === "file") return "Choose a file from your device. ApplyFlow checks it before storing or importing it.";
      if (type === "password") return "Enter the " + label.toLowerCase() + ". Passwords are handled securely by ApplyFlow.";
      if (control.tagName === "SELECT") return "Choose " + label.toLowerCase() + ". This controls how " + sectionFor(control) + " is handled.";
      if (helperText) return label + ". " + helperText;
      if (/search|query|filter/i.test(key + " " + label)) return "Use this field to narrow the displayed " + sectionFor(control) + ". Clear it to show all matching records.";
      return "Enter " + label.toLowerCase() + ". This value is saved with " + sectionFor(control) + " and helps keep the related record accurate.";
    }
    function buttonDescription(control) {
      var text = (control.getAttribute("aria-label") || control.innerText || control.textContent || "").replace(/\s+/g, " ").trim();
      var key = text.toLowerCase().replace(/[\s…]+/g, " ").trim();
      if (buttonHelp[key]) return buttonHelp[key];
      var title = control.getAttribute("title");
      if (title) return title;
      var context = sectionFor(control);
      if (/save|update/i.test(text)) return "Save your changes to " + context + ".";
      if (/delete|remove|clear/i.test(text)) return "Remove the selected item or data from " + context + ". Review the confirmation before continuing.";
      if (/run|sync|refresh|discover/i.test(text)) return "Run this " + context + " action now and refresh the information shown.";
      if (/add|create|new/i.test(text)) return "Add a new item to " + context + ". Review the form before saving.";
      if (/export|download/i.test(text)) return "Download a copy of the information shown in " + context + ".";
      if (/cancel|close|back/i.test(text)) return "Leave this view without submitting the current form.";
      return text ? "Use this action to " + text.toLowerCase() + " in " + context + "." : "Use this control to continue in " + context + ".";
    }
    function linkDescription(link) {
      var text = (link.innerText || link.textContent || link.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
      var key = text.toLowerCase();
      if (link.getAttribute("title")) return link.getAttribute("title");
      if (sectionHelp[key]) return sectionHelp[key];
      if (link.classList.contains("nav-link")) return "Open the " + text + " area to manage or review that part of ApplyFlow.";
      if (link.classList.contains("tab")) return "Open the " + text + " option or section.";
      if (/^(previous|next)$/.test(key)) return "Move to the " + key + " page of these results.";
      return text ? "Open " + text + " in ApplyFlow." : "Open the linked ApplyFlow view.";
    }
    function addIcon(container, message) {
      if (!container || container.querySelector(":scope > .info-icon")) return;
      var icon = document.createElement("span");
      icon.className = "tip info-icon";
      icon.setAttribute("data-info-tooltip", message);
      icon.setAttribute("aria-label", message);
      icon.setAttribute("aria-expanded", "false");
      icon.setAttribute("role", "button");
      icon.setAttribute("tabindex", "0");
      icon.textContent = "i";
      container.appendChild(icon);
    }
    function enhance(root) {
      var scope = root && root.querySelectorAll ? root : document;
      scope.querySelectorAll("input:not([type=hidden]), select, textarea").forEach(function (control) {
        if (control.closest(".info-icon")) return;
        var label = labelFor(control);
        var message = fieldDescription(control);
        if (label) addIcon(label, message);
        else if (control.parentElement) addIcon(control.parentElement, message);
      });
      scope.querySelectorAll("button:not(.info-icon), [role=tab], a.btn, a.btn-primary, a.btn-secondary, a.btn-danger, a.btn-success, a.btn-ghost, a.tab, a.nav-link, a.stat, a[title], details > summary").forEach(function (control) {
        if (control.classList.contains("info-trigger")) return;
        var message = control.tagName === "A" ? linkDescription(control) : buttonDescription(control);
        control.classList.add("info-trigger");
        control.setAttribute("data-info-tooltip", message);
      });
      scope.querySelectorAll("section.card h2, section.card h3, .card-header h2, .card-header h3").forEach(function (heading) {
        if (heading.querySelector(".info-icon")) return;
        var title = cleanText(heading);
        var message = sectionHelp[title.toLowerCase()] || (title ? "This section contains the controls and information for " + title.toLowerCase() + "." : "More information about this section.");
        addIcon(heading, message);
      });
    }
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

    enhance(document);
    document.addEventListener("htmx:afterSwap", function (event) { enhance(event.target); });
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
