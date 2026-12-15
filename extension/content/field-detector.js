/* Finds the questions on the page and what each one asks: label, nearby text, options, required, current value.
 * Native inputs, selects, textareas, radio/checkbox groups, ARIA comboboxes (React-Select, Workday...) and file inputs. */
(function (AF) {
  "use strict";
  var U = AF.utils;
  var SKIP_TYPES = /^(hidden|submit|button|reset|image|search|password)$/;

  function labelFor(el) {
    var parts = [];
    if (el.getAttribute("aria-labelledby")) parts.push(U.byIds(el.getAttribute("aria-labelledby"), el.ownerDocument));
    if (el.id) {
      try { el.ownerDocument.querySelectorAll('label[for="' + CSS.escape(el.id) + '"]').forEach(function (l) { parts.push(U.textOf(l)); }); } catch (e) { /* bad id */ }
    }
    var wrap = el.closest("label");
    if (wrap) parts.push(U.textOf(wrap));
    if (el.getAttribute("aria-label")) parts.push(el.getAttribute("aria-label"));
    var adapter = AF.adapter && AF.adapter.label && AF.adapter.label(el);
    if (adapter) parts.unshift(adapter);
    var text = U.clean(parts.filter(Boolean).join(" "));
    return text || nearbyText(el);
  }

  // The closest text before the control (question text in a div above an input), within a few levels.
  function nearbyText(el) {
    var node = el;
    for (var depth = 0; depth < 4 && node && node !== document.body; depth++) {
      var prev = node.previousElementSibling;
      while (prev) {
        if (!prev.matches("input,select,textarea,button") && !prev.querySelector("input,select,textarea")) {
          var t = U.textOf(prev);
          if (t && t.length < 250) return t;
        }
        prev = prev.previousElementSibling;
      }
      node = node.parentElement;
      if (node) {
        var own = Array.prototype.filter.call(node.childNodes, function (n) { return n.nodeType === 3; }).map(function (n) { return n.textContent; }).join(" ");
        if (U.clean(own)) return U.clean(own).slice(0, 250);
      }
    }
    return "";
  }

  function groupQuestion(inputs) {
    var first = inputs[0];
    var fs = first.closest("fieldset");
    if (fs && fs.querySelector("legend")) return U.textOf(fs.querySelector("legend"));
    var rg = first.closest("[role=radiogroup],[role=group]");
    if (rg) {
      var t = rg.getAttribute("aria-labelledby") ? U.byIds(rg.getAttribute("aria-labelledby"), first.ownerDocument) : rg.getAttribute("aria-label");
      if (t) return U.clean(t);
    }
    var adapter = AF.adapter && AF.adapter.label && AF.adapter.label(first, true);
    if (adapter) return adapter;
    // the common ancestor of the group, then the text just before it
    var common = first.parentElement;
    while (common && !inputs.every(function (i) { return common.contains(i); })) common = common.parentElement;
    return common ? nearbyText(common) || nearbyText(first) : nearbyText(first);
  }

  function optionLabel(input) {
    var l = labelFor(input);
    return l || input.value;
  }

  function isRequired(el, label) {
    return !!(el.required || el.getAttribute("aria-required") === "true" || /\*\s*$|\(required\)|\brequired\b/i.test(label || ""));
  }

  function contextOf(el) {
    var sec = el.closest("section,fieldset,[role=group],[class*=section i],[data-automation-id]");
    var h = sec && sec.querySelector("h1,h2,h3,h4,legend");
    return h ? U.textOf(h).slice(0, 120) : "";
  }

  function base(el, kind) {
    return {
      uid: U.uid(el), kind: kind, name: el.getAttribute("name") || "", id: el.id || "", placeholder: el.getAttribute("placeholder") || "",
      autocomplete: el.getAttribute("autocomplete") || "", inputType: (el.getAttribute("type") || "").toLowerCase(), context: contextOf(el),
    };
  }

  AF.detect = function (root) {
    root = root || document;
    var fields = [], seenGroups = {};
    AF.registry = AF.registry || {};
    var controls = root.querySelectorAll("input, select, textarea, [role=combobox], button[aria-haspopup=listbox]");
    controls.forEach(function (el) {
      if (el.closest("[data-af-ignore]")) return;
      var tag = el.tagName, type = (el.getAttribute("type") || "text").toLowerCase();
      if (tag === "INPUT" && SKIP_TYPES.test(type)) return;
      if (el.disabled || el.readOnly && tag === "INPUT" && type !== "file" && el.getAttribute("role") !== "combobox") return;
      if (type !== "file" && type !== "radio" && type !== "checkbox" && !U.visible(el)) return;
      if ((type === "radio" || type === "checkbox") && !U.visible(el) && !U.visible(el.closest("label") || el.parentElement)) return;

      if (tag === "INPUT" && (type === "radio" || type === "checkbox")) {
        var form = el.form || el.closest("form") || root;
        var gkey = type + ":" + (el.name || "") + ":" + (el.name ? "" : (el.closest("fieldset,[role=group],[role=radiogroup]") ? U.uid(el.closest("fieldset,[role=group],[role=radiogroup]")) : U.uid(el)));
        if (seenGroups[gkey]) return;
        var members = el.name
          ? Array.prototype.filter.call(form.querySelectorAll('input[type="' + type + '"]'), function (x) { return x.name === el.name; })
          : (el.closest("fieldset,[role=group],[role=radiogroup]") ? Array.prototype.slice.call(el.closest("fieldset,[role=group],[role=radiogroup]").querySelectorAll('input[type="' + type + '"]')) : [el]);
        seenGroups[gkey] = true;
        if (type === "checkbox" && members.length === 1) {
          var f1 = base(el, "checkbox");
          f1.label = labelFor(el); f1.required = isRequired(el, f1.label); f1.value = el.checked;
          AF.registry[f1.uid] = { el: el, kind: "checkbox" };
          fields.push(f1); return;
        }
        var f = base(members[0], type === "radio" ? "radio" : "checkbox_group");
        f.label = groupQuestion(members);
        f.options = members.map(function (m) { return { value: m.value, label: optionLabel(m) }; });
        f.required = members.some(function (m) { return isRequired(m, ""); }) || isRequired(members[0], f.label);
        f.value = members.filter(function (m) { return m.checked; }).map(function (m) { return m.value; });
        AF.registry[f.uid] = { el: members[0], members: members, kind: f.kind };
        fields.push(f); return;
      }
      if (tag === "SELECT") {
        var fs = base(el, el.multiple ? "multiselect" : "select");
        fs.label = labelFor(el);
        fs.options = Array.prototype.map.call(el.options, function (o) { return { value: o.value, label: U.clean(o.textContent) }; });
        fs.required = isRequired(el, fs.label);
        fs.value = el.multiple ? Array.prototype.filter.call(el.options, function (o) { return o.selected; }).map(function (o) { return o.value; }) : el.value;
        AF.registry[fs.uid] = { el: el, kind: fs.kind };
        fields.push(fs); return;
      }
      if (el.getAttribute("role") === "combobox" || el.matches("button[aria-haspopup=listbox]")) {
        if (tag === "SELECT") return;
        var fc = base(el, "combobox");
        fc.label = labelFor(el);
        fc.required = isRequired(el, fc.label);
        fc.value = tag === "INPUT" ? el.value : (U.textOf(el) && !/^select|^choose/i.test(U.textOf(el)) ? U.textOf(el) : "");
        // a combobox shows what's selected next to the input (React-Select)
        var shown = el.closest("[class*=container i],[class*=control i]");
        var single = shown && shown.querySelector("[class*=singleValue i],[class*=single-value i]");
        if (single) fc.value = U.textOf(single);
        fc.options = []; // read when opened
        AF.registry[fc.uid] = { el: el, kind: "combobox" };
        fields.push(fc); return;
      }
      var kind = tag === "TEXTAREA" ? "textarea" : type === "file" ? "file" : type === "date" ? "date" : "text";
      var ft = base(el, kind);
      ft.label = labelFor(el);
      ft.required = isRequired(el, ft.label);
      ft.value = kind === "file" ? (el.files && el.files.length ? el.files[0].name : "") : el.value;
      if (kind === "file") ft.accept = el.getAttribute("accept") || "";
      AF.registry[ft.uid] = { el: el, kind: kind };
      fields.push(ft);
    });
    return fields;
  };
})(self.AF = self.AF || {});
