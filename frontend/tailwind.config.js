/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["../app/templates/**/*.html", "../app/static/js/app.js", "../app/templating.py"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "Roboto", "Helvetica Neue", "Arial", "sans-serif"],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"],
      },
      colors: {
        brand: {
          50: "#eef4ff", 100: "#dbe6fe", 200: "#bfd2fe", 300: "#93b4fd", 400: "#608bfa",
          500: "#3b66f5", 600: "#2548ea", 700: "#1d37d7", 800: "#1e2fae", 900: "#1e2d89", 950: "#171e54",
        },
      },
      boxShadow: { card: "0 1px 2px rgba(16,24,40,.04), 0 1px 3px rgba(16,24,40,.06)" },
    },
  },
  plugins: [],
};
