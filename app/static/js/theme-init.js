// Runs before first paint (loaded without defer) so a dark page never flashes light. CSP-safe external file.
(function () {
  "use strict";
  var choice = "system";
  try { choice = localStorage.getItem("applyflow-theme") || "system"; } catch (_) { /* storage blocked */ }
  var dark = choice === "dark" || (choice === "system" && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
  document.documentElement.setAttribute("data-theme-choice", choice);
})();
