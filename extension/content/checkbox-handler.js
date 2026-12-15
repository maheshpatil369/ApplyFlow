/* Radio buttons and checkboxes. Clicking (not setting .checked) keeps React and other frameworks in sync.
 * Existing ticks are never removed; consent boxes are only ticked after you confirm in the extension. */
(function (AF) {
  "use strict";
  var U = AF.utils;

  function clickTarget(input) {
    if (U.visible(input)) return input;
    return (input.id && input.ownerDocument.querySelector('label[for="' + CSS.escape(input.id) + '"]')) || input.closest("label") || input.parentElement;
  }

  AF.checkbox = {
    setChecked: function (input, checked) {
      if (input.checked === checked) return true;
      U.click(clickTarget(input));
      if (input.checked !== checked) { // some custom widgets ignore synthetic label clicks
        var desc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "checked");
        desc.set.call(input, checked);
        input.dispatchEvent(new Event("click", { bubbles: true }));
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
      }
      return input.checked === checked;
    },
    pickRadio: function (members, index) { return index >= 0 && members[index] ? this.setChecked(members[index], true) : false; },
    checkMany: function (members, indexes) {
      var self = this;
      return indexes.map(function (i) { return members[i] ? self.setChecked(members[i], true) : false; }).every(Boolean);
    },
  };
})(self.AF = self.AF || {});
