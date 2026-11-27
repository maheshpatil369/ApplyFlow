# Third-party notices

ApplyFlow's own code is MIT-licensed (see `LICENSE`). It bundles or depends on:

| Component | Where | License |
|---|---|---|
| htmx 2.0.11 | `app/static/js/htmx.min.js` (vendored, unmodified) | Zero-Clause BSD (0BSD) |
| Tailwind CSS 3.4 | used at build time to generate `app/static/css/app.css` | MIT |
| Python dependencies | installed from PyPI (`requirements.txt`) | see each package; PyMuPDF is AGPL-3.0 / commercial |

**PyMuPDF licence note:** PyMuPDF is dual-licensed under AGPL-3.0 or a commercial licence from Artifex.
Running ApplyFlow privately for yourself is unaffected. If you offer ApplyFlow as a network service to
other people, review the AGPL obligations (or swap PDF extraction to an alternative such as `pypdf`).

**Reference project:** the idea of an email/Excel job-application helper was informed by
[DeepDN/Job-application-email-automation-](https://github.com/DeepDN/Job-application-email-automation-) (MIT).
No code was copied from it; ApplyFlow is an independent implementation.
