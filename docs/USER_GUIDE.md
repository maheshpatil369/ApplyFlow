# User guide

## 1. First run
1. Log in, then complete the **onboarding wizard**: your details, target roles and experience, locations and work modes,
   skills and keywords. You can change all of it later in **Settings & Security**. Saving preferences re-scores active jobs.
2. **Sources → Add a source.** Add the job boards of companies you like (see [SOURCES.md](SOURCES.md)), then *Run now*.
3. **Resume Library → Upload** one or more PDF resumes and tag them by role (backend, frontend, …).
4. **Settings → Gmail → Connect Gmail** when you're ready to email recruiters. The default mode is *Draft only*.

## 2. Daily routine
1. **Overview** shows new leads today against your target, setup steps, top leads and anything waiting for you.
   If you got fewer leads than the target, it tells you so. ApplyFlow never invents leads.
2. **Job Discovery** lets you search, filter (status, source, work mode, fresher-eligible, today, minimum score) and
   sort. Click **Why this score?** to see the breakdown. Use *Save* to keep a job and *Hide* to mark it Not Relevant.
3. Open a job and read the details. They are shown exactly as published, and unknown fields say “Not listed”.
4. **Open official application** opens the employer's own site in a new tab. Apply there yourself.
5. Back in ApplyFlow, **Mark applied** with the date, any portal confirmation or reference, notes and a follow-up date.
6. If the posting published a recruitment email, **Create email draft**.

## 3. Reviewing and sending an email
The draft page has three parts:
- **Edit**: subject, message and attachment. The resume ApplyFlow suggests shows its match score, matched and
  missing skills. If confidence is low or two resumes are close, you must pick one, or *No attachment*.
- **Final preview**: From, To, Subject, Attachment (name and size) and the exact body. If you edit, save first: approval
  is tied to the content shown here.
- **Checks + Approve**: blocking issues (red) and warnings (amber, e.g. word count or spam-like phrases). Tick
  *I reviewed…* and press the button. Depending on the mode it either creates a Gmail draft, sends a test to yourself,
  or sends one email to the recipient.

“Sent” means Gmail accepted the email. It does not mean it reached the inbox or was read.

**Recipient rules:** an address can only be emailed if its public source (provenance) is recorded. Addresses found
in a job posting are recorded automatically. For imported or manual contacts, record the URL on the contact page.
Do-not-contact, bounced and invalid addresses are blocked. The same recruiter isn't emailed again within your
cooldown period (30 days by default).

## 4. Templates
**Email Studio** lists templates (fresher application, internship, referral/guidance, follow-up) and your draft history.
Variables such as `{company}`, `{job_title}` and `{relevant_skills}` are filled from real data only. When a value is
missing, the whole sentence is left out and the preview tells you which. `{relevant_skills}` only lists skills that
appear in both the job and your resume or profile. Use *Render preview* to test a template against your profile.

## 5. Follow-ups
**Follow-up Manager**: pick an interval (1, 2, 3, 5 or 7 days, or a custom value up to 7) and filter by *sent X days ago*,
date range, company, title, recipient, resume or status. Eligible rows can be selected. **Create follow-up drafts**
makes one threaded “Re:” draft per application, and each one is reviewed and approved individually in the Sending Queue.
Applications with a reply, bounce, do-not-contact flag or invalid address, or that you marked *No follow-up*, *Replied*
or *Closed*, are excluded. By default each application gets at most one follow-up (Settings → Sending allows 2).

## 6. Tracking
**Tracking & History** shows every send attempt (mode, result, Gmail IDs, attachment), inbound messages classified as
reply, auto-reply, hard or soft bounce or opt-out, and the approval audit. Use **Sync now** (it also runs every
30 minutes), or **Full resync** if something looks off. If a classification is wrong, correct it with the dropdown.
Opt-out replies automatically mark the contact do-not-contact.

**Job Applications** lists all applications. Each one has a timeline: discovered → reviewed → applied on portal →
drafted → approved → sent → reply or bounce → follow-up.

## 7. Importing and exporting
- **Contact Import → Upload** a CSV, XLSX or PDF. Map the columns, preview the rows and import. Duplicates and invalid
  rows are reported, and importing never sends anything. Choose *Job leads* to import a spreadsheet of jobs.
- Exports (CSV or XLSX) of jobs, applications, contacts and analytics are available on the relevant pages and in
  Settings.

## 8. Analytics
Measured values only: jobs discovered (per day and source), saved, applied, emails sent, replies, bounces, follow-ups
due and sent, response rate (= replies ÷ (application emails sent − hard bounces)), median days from discovery to
application, and resume usage by role.

## 9. Keyboard and mobile
Everything is reachable with Tab and Enter. Focus rings are visible, and Esc closes the mobile menu. On phones,
open the menu with the ☰ button.
