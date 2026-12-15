# ApplyFlow Auto Apply — Chrome extension

Fills job application forms from your ApplyFlow profile, uploads your ApplyFlow resume, and submits only after you
review and confirm. All answers come from **ApplyFlow → Auto Apply**; the extension stores no profile of its own.

## Install (developer mode)

1. Open `chrome://extensions` in Chrome, Edge or Brave and turn on **Developer mode**.
2. Click **Load unpacked** and choose this `extension` folder.
3. Pin **ApplyFlow Auto Apply** to the toolbar.

## Connect it to your account

1. In ApplyFlow, open **Auto Apply**, scroll to **Browser extension** and click **Create connection code**.
   The code is shown once; it starts with `afx_`.
2. Click the extension icon, enter your ApplyFlow address (https, or `http://localhost` / `http://127.0.0.1` for a local
   copy) and paste the code. Chrome asks once for permission to reach that address.
3. To disconnect, use **Disconnect** in the popup, or click **Disconnect** next to the browser on the Auto Apply page.

## Apply to a job

1. Open the application form and click the extension icon.
2. **Analyse & autofill**: known answers are filled, your resume is uploaded, and the rest is listed for review
   (suggested answers, unknown questions, and consent boxes, which are ticked only if you tick them).
3. For multi-step forms use **Go to next step**, then **Analyse again**.
4. Tick **I have reviewed every answer on this application**, click **Submit application** and confirm. The extension clicks the site's
   own button and waits for its confirmation. Only a confirmed submission is saved as *Applied* in ApplyFlow.

## What it never does

- Guess personal, diversity, date-of-birth, citizenship or work-authorisation answers.
- Agree to terms, privacy policies or declarations for you.
- Submit without your confirmation, or report an application as submitted without the site confirming it.
- Solve CAPTCHAs or verification codes.
- Store ID numbers such as Aadhaar or PAN. It keeps only the server address and token, and keeps profile data in
  session storage, which clears when the browser closes.

## Permissions

`activeTab`, `scripting` and `storage`. Access to your ApplyFlow server, and to a job site after you submit (to read
its confirmation page), is requested only when needed.

## Tests

```
node extension/test/brain.test.js          # decision brain unit tests
python3 extension/test/server.py 8770      # local mock application forms (Greenhouse-, Workday-style, CAPTCHA)
```

The mock forms at `http://127.0.0.1:8770/greenhouse.html`, `/workday.html` and `/captcha.html` are safe to submit:
the mock server only stores the last submission (`/last`).
