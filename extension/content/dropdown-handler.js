/* Native and custom dropdowns. Custom ones (React-Select, Workday, MUI, Headless UI...) are opened, optionally typed
 * into to search, and the matching [role=option] is clicked; the result is checked afterwards. */
(function (AF) {
  "use strict";
  var U = AF.utils;

  function visibleOptions(doc) {
    var sel = '[role=option], [class*="option" i]:not([class*="options" i]):not(input):not(select), li[data-value], [data-automation-id="promptOption"]';
    return Array.prototype.filter.call(doc.querySelectorAll(sel), function (o) { return U.visible(o) && U.textOf(o); });
  }

  AF.dropdown = {
    selectNative: function (el, index) {
      if (index < 0 || index >= el.options.length) return false;
      el.focus();
      var desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
      desc.set.call(el, el.options[index].value);
      el.selectedIndex = index;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      el.dispatchEvent(new FocusEvent("blur"));
      return el.selectedIndex === index;
    },
    selectMultiple: function (el, indexes) {
      indexes.forEach(function (i) { if (el.options[i]) el.options[i].selected = true; });
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return indexes.every(function (i) { return el.options[i] && el.options[i].selected; });
    },
    // Opens a custom dropdown and returns its options [{label, node}] (closes it again unless keepOpen).
    readOptions: function (el, keepOpen) {
      var doc = el.ownerDocument;
      var before = visibleOptions(doc);
      U.click(el);
      if (el.tagName === "INPUT") { el.focus(); U.key(el, "ArrowDown"); }
      return U.waitFor(function () { var o = visibleOptions(doc).filter(function (x) { return before.indexOf(x) < 0; }); return o.length ? o : null; }, 1500)
        .then(function (opts) {
          opts = opts || visibleOptions(doc);
          var list = opts.map(function (n) { return { label: U.textOf(n), node: n }; });
          if (!keepOpen) { U.key(el, "Escape"); if (el.blur) el.blur(); }
          return list;
        });
    },
    selectCustom: function (el, answer, opts) {
      var self = this;
      var doc = el.ownerDocument;
      var typed = el.tagName === "INPUT" && !el.readOnly && typeof answer === "string";
      var pick = function (list) {
        var idx = AF.matchOption(list.map(function (o) { return { label: o.label, value: o.label }; }), answer, opts);
        if (idx < 0) return null;
        U.click(list[idx].node);
        return list[idx].label;
      };
      return self.readOptions(el, true).then(function (list) {
        var got = pick(list);
        if (got || !typed) return got;
        // searchable: type the answer and wait for the filtered list
        U.setNativeValue(el, String(answer));
        return U.waitFor(function () { var l = visibleOptions(doc); return l.length ? l : null; }, 2000).then(function (l2) {
          return l2 ? pick(l2.map(function (n) { return { label: U.textOf(n), node: n }; })) : null;
        });
      }).then(function (label) {
        if (!label) { U.key(el, "Escape"); return { ok: false }; }
        return U.sleep(150).then(function () {
          var container = el.closest("[class*=container i],[data-automation-id],div") || el.parentElement;
          var shownText = U.norm(U.textOf(container) + " " + (el.value || "") + " " + U.textOf(el));
          return { ok: shownText.indexOf(U.norm(label)) >= 0 || el.getAttribute("aria-expanded") === "false", label: label };
        });
      });
    },
  };
})(self.AF = self.AF || {});
