/* Fills one field with a decided answer. Fields that already have a value you typed are left alone. */
(function (AF) {
  "use strict";
  var U = AF.utils;

  AF.filler = {
    alreadyAnswered: function (field, reg) {
      if (reg.el.dataset.afFilled) return false; // ours: may be refreshed
      var v = field.value;
      if (Array.isArray(v)) return v.length > 0 && field.kind !== "checkbox_group";
      if (field.kind === "select") { var el = reg.el; return el.selectedIndex > 0 || (el.selectedIndex === 0 && el.options[0] && !/^(|select|choose|--)/i.test(U.clean(el.options[0].textContent)) && el.value !== ""); }
      if (field.kind === "checkbox") return false;
      return v !== "" && v !== false && v != null;
    },
    fill: function (field, decision) {
      var reg = AF.registry[field.uid];
      if (!reg || !reg.el.isConnected) return Promise.resolve({ ok: false, error: "Field is no longer on the page." });
      var el = reg.el, ok = false;
      var done = function (res) { if (res.ok) el.dataset.afFilled = "1"; return res; };
      try {
        switch (field.kind) {
          case "text": case "textarea": case "date": {
            var value = String(decision.value);
            U.setNativeValue(el, value);
            ok = U.clean(el.value) === U.clean(value);
            return Promise.resolve(done({ ok: ok, error: ok ? "" : "The site changed or rejected the value." }));
          }
          case "select":
            ok = AF.dropdown.selectNative(el, decision.optionIndex);
            return Promise.resolve(done({ ok: ok }));
          case "multiselect":
            ok = AF.dropdown.selectMultiple(el, decision.optionIndexes || []);
            return Promise.resolve(done({ ok: ok }));
          case "radio":
            ok = AF.checkbox.pickRadio(reg.members, decision.optionIndex);
            return Promise.resolve(done({ ok: ok }));
          case "checkbox_group":
            ok = AF.checkbox.checkMany(reg.members, decision.optionIndexes || []);
            return Promise.resolve(done({ ok: ok }));
          case "checkbox": {
            var want = decision.value === true || decision.value === "yes";
            ok = AF.checkbox.setChecked(el, want);
            return Promise.resolve(done({ ok: ok }));
          }
          case "combobox":
            return AF.dropdown.selectCustom(el, decision.compare !== undefined ? decision.compare : decision.value, { numeric: !!decision.numeric })
              .then(function (r) { return done({ ok: r.ok, error: r.ok ? "" : "Couldn't pick an option in this dropdown." }); });
          default:
            return Promise.resolve({ ok: false, error: "Unsupported field." });
        }
      } catch (e) {
        return Promise.resolve({ ok: false, error: "Couldn't fill this field." });
      }
    },
  };
})(self.AF = self.AF || {});
