/** @type {import('tailwindcss').Config} */
// Colours are CSS variables (defined in input.css) so the light and dark themes are two sets of tokens rather than
// a pile of overrides: every page, including future ones, gets dark mode automatically. Steps 400–600 of the hue
// families stay constant (solid buttons, chart marks); neutrals, tints (50–300) and text shades (700–900) flip.
const v = (name) => `rgb(var(--c-${name}) / <alpha-value>)`;
const scale = (family, steps) => Object.fromEntries(steps.map((s) => [s, v(`${family}-${s}`)]));
const ALL = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950];

module.exports = {
  darkMode: "class",
  content: ["../app/templates/**/*.html", "../app/static/js/app.js", "../app/templating.py"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "Roboto", "Helvetica Neue", "Arial", "sans-serif"],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"],
      },
      colors: {
        surface: v("surface"),
        canvas: v("canvas"),
        slate: scale("slate", ALL),
        brand: scale("brand", ALL),
        emerald: scale("emerald", ALL),
        amber: scale("amber", ALL),
        red: scale("red", ALL),
        blue: scale("blue", ALL),
        violet: scale("violet", ALL),
        chart: { 1: v("chart-1"), 2: v("chart-2"), grid: v("chart-grid") },
      },
      boxShadow: {
        card: "0 1px 2px rgb(var(--c-shadow) / .05), 0 1px 3px rgb(var(--c-shadow) / .07)",
        pop: "0 10px 30px rgb(var(--c-shadow) / .18)",
      },
    },
  },
  plugins: [],
};
