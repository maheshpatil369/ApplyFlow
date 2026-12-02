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
**Follow-ups** has tabs: *Create follow-ups* (below), *Pending review*, *Scheduled* (campaign follow-ups), *Overdue* and
*Sent* — each with company/position filters, links to the original conversation, edit, change date, pause and stop.
**Create follow-ups**: pick an interval (1, 2, 3, 5 or 7 days, or a custom value up to 7) and filter by *sent X days ago*,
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

## 10. Company Research
**Company Research → Research** with a website such as `abctech.com`. ApplyFlow reads the company's homepage and careers
page and, if it uses Greenhouse, Lever, Ashby or SmartRecruiters, lists its openings from the official API. The profile
shows the overview (each value from the official site, otherwise “Not found”), the careers page, every opening with its
department, location, work mode, experience, skills, posting date and **application URL**, ranked by **match** (open
“Why this match?”). Buttons: *Apply on official site*, *Description*, *Create email draft*, *Add best matches to an
outreach campaign*. Set a status (Researching → Suitable → Contacted → Applied → Replied → Interview → Rejected /
No response / Closed). Know their board but it wasn't detected? Enter it under *Edit details* and research again.

## 11. HR Outreach
1. **HR Outreach**: company name and/or website, one or more HR emails, how you got the address (required), and one or
   more positions (*Add position*, or tick openings found at the company). Optionally a custom note (inserted as written)
   and the follow-up schedule (default: every 2 days, up to 3 emails per thread, max 3 per day).
2. *Generate emails for review* creates one thread per position × recipient. Previous emails to an address are shown as
   you type it; duplicates need *Create anyway*.
3. On the campaign page check each position's **resume** (change it → its emails are regenerated), each email (*Edit*,
   *Regenerate*, *Preview*), and optionally *Send test copies to me*.
4. Tick the confirmation and **Approve**, **Approve & send first emails now**, or **Approve & set up automation…**

## 11a. Quick Send
**Quick Send** (top bar, Dashboard or HR Outreach) opens a small pop-up with just **Email** and **Position / role**.
The button follows the header switch: *Send now* (Live ON), *Create Gmail draft* (Live OFF) or *Send test to me*. Your
best-matching resume is attached and the email is written from your profile only. If the address is a company address
(not Gmail/Yahoo/…), a placeholder company named after the domain is created. Anything needing attention (no name in your
profile, no resume, Gmail not connected, an unsure resume match in strict mode) is kept as a draft with the reason. The
result lists links to add the skipped details later: contact name and notes, company name, website and research. The same
person can't be emailed twice for the same role, and a second role within the re-contact period should go through HR
Outreach (several positions at once) or Follow-ups. Do-not-contact, bounced and invalid addresses are refused.

## 12. Campaign Automation (optional)
Enable it once in **Settings → Campaign automation** (acknowledgement required). Then *Activate automated schedule…*
shows exactly which emails, attachments and times will be used; tick and activate. Automated sending happens only in
**Live** mode. Each thread stops on a reply (and, by default, pauses that recipient's other positions), an opt-out, a
hard bounce, a do-not-contact/invalid flag or when its emails are used up; campaigns pause if Gmail authorization
expires. Limits defer sending to the next day. Pause/resume/cancel a campaign, or pause/postpone/stop one thread.
**Emergency stop** (Settings or Campaigns page) halts all automated sending immediately.

## 13. Email Tracking
**Email Tracking** lists every email with one status (hover a status for its meaning) and filters for company, HR email,
position, status, dates, resume and campaign. Click an email for its timeline (approved, accepted by Gmail, follow-up
scheduled, reply, campaign stopped…). “Delivered” is only shown when a reply or auto-reply proves it; opens are not tracked.
The other tabs keep the inbound classification (with manual correction), the send log and the approval audit.

## 14. Resume check & missing PDFs
**Settings → Resume check**: *Approve all resumes* always attaches the best-matching resume for each position and never
stops to ask; *Match strictly* (default) asks you to choose when the best match is weak or two resumes score close. You
can change any position's resume on the campaign page in both modes. If a resume shows **PDF missing** (its file was
lost on the server), open it and use **Replace PDF** — everything that uses it stays linked. An email is never sent
without the PDF it promises.

## 15. Version
The bottom of **Settings** shows the website version (v0.1, v0.2, …), which goes up automatically each time a new
version is deployed, with when it went live and the commit it came from. Open *Release history* for earlier versions.

## 16. Live / Draft switch
The switch in the top bar is **Live OFF · Draft mode** (blue) or **Live ON** (green). Draft mode: approving creates a
Gmail draft and nothing is sent, and automated campaigns wait. Turning Live ON asks you to confirm and needs Gmail
connected. Amber means Test mode (emails go only to you); set it in Settings → Sending. Turning Live OFF is instant.

## 17. Typing suggestions
Click into a field such as *Hiring positions*, *Company*, *HR email*, *Skills* or *Preferred cities* and start typing:
up to 8 matches appear (your own data first, then common values). Use ↑/↓ and Enter (or Tab), or tap a suggestion; Esc
closes the list. Fields that take several values (skills, cities, emails) complete the word you are typing.

## 18. Clock and scheduling
The date and time under the ApplyFlow logo is the server's time in your time zone (IST) — the same clock all schedules
use. Start times can only be **now or later**: if you pick a time that has passed, it moves to the next available time
and says so. The default start follows the current time. Scheduled emails are sent **by the server**, within about a
minute of their time, even when you are not on the website or your computer is off. The campaign page's **Will it send
on time?** list shows what, if anything, would stop it (for example Live mode OFF, or Gmail needing a reconnect).
If the server itself is down at the scheduled time, the email goes out as soon as it is back up.

## 19. Audit log
**Settings → Audit log** lists everything ApplyFlow recorded: sign-ins, sending, approvals, campaign changes, settings,
data exports and more. Nothing is dropped; use **Search** (results update as you type; every word must match), **Type**
(a whole category or one exact event), **Who** (you, automation, system) and **From / To** dates. *Older / Newer* page
through results; **Download CSV** exports exactly what is filtered. Secrets (passwords, tokens) are never written to it.

## 20. Theme
The ◐ button in the top bar cycles **System → Light → Dark**; *System* follows your device setting.
