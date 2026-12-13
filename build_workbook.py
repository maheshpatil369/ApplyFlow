"""Generates Career_Roadmap_Dec2026_Apr2027.xlsx — personal career roadmap workbook."""
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import CellIsRule, DataBarRule
from datetime import date, timedelta

OUT = "Career_Roadmap_Dec2026_Apr2027.xlsx"
HDR_FILL = PatternFill("solid", fgColor="1F3864")
HDR_FONT = Font(bold=True, color="FFFFFF", size=11)
TITLE_FONT = Font(bold=True, size=16, color="1F3864")
NOTE_FONT = Font(italic=True, size=9, color="7F7F7F")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
ALT_FILL = PatternFill("solid", fgColor="F2F6FC")
WRAP = Alignment(wrap_text=True, vertical="top")

PRIORITY_FILLS = {
    "P1": "C6EFCE", "HIGH": "C6EFCE", "ELIGIBLE": "C6EFCE", "YES": "C6EFCE",
    "P2": "FFEB9C", "MEDIUM": "FFEB9C", "LIKELY": "FFEB9C", "CONDITIONAL": "FFEB9C",
    "P3": "FFC7CE", "LOW": "FFC7CE", "NOT ELIGIBLE": "FFC7CE", "NO": "FFC7CE", "SKIP": "FFC7CE",
}

wb = Workbook()
wb.remove(wb.active)


def sheet(name, title, headers, rows, widths, note=None, tab=None):
    ws = wb.create_sheet(name)
    if tab:
        ws.sheet_properties.tabColor = tab
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    r0 = 2
    if note:
        ws["A2"] = note
        ws["A2"].font = NOTE_FONT
        ws["A2"].alignment = Alignment(wrap_text=True)
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))
        ws.row_dimensions[2].height = 45
        r0 = 3
    hr = r0 + 1
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=hr, column=c, value=h)
        cell.fill, cell.font, cell.border = HDR_FILL, HDR_FONT, BORDER
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    ws.row_dimensions[hr].height = 32
    for i, row in enumerate(rows):
        r = hr + 1 + i
        for c, v in enumerate(row, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.border, cell.alignment = BORDER, WRAP
            if i % 2:
                cell.fill = ALT_FILL
            if isinstance(v, str) and v.upper() in PRIORITY_FILLS:
                cell.fill = PatternFill("solid", fgColor=PRIORITY_FILLS[v.upper()])
                cell.font = Font(bold=True)
            if isinstance(v, str) and v.startswith("http"):
                cell.hyperlink = v
                cell.font = Font(color="0563C1", underline="single")
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = ws.cell(row=hr + 1, column=2)
    if rows:
        ws.auto_filter.ref = f"A{hr}:{get_column_letter(len(headers))}{hr + len(rows)}"
    return ws, hr


VERIFY = ("ACCURACY NOTE: Recruitment details below are from the most recent cycles known (up to mid-2026) and are "
          "HISTORICAL unless marked CONFIRMED. No 2026-27 dates are invented. 'Not announced' = check official site. "
          "Always re-check eligibility in the official notification PDF before applying.")

# ---------------------------------------------------------------- 0. README
ws = wb.create_sheet("00_README")
ws.sheet_properties.tabColor = "1F3864"
ws["A1"] = "Mahesh Patil – 5-Month Career Roadmap (Dec 2026 – Apr 2027)"
ws["A1"].font = Font(bold=True, size=18, color="1F3864")
lines = [
    ("Prepared", "30 Nov 2026"),
    ("Priority order", "1) Private IT job  2) DSA + interviews  3) In-demand skills  4) Common govt syllabus  5) Banking IT / Defence IT"),
    ("Time budget", "Weekdays 1–2 h | Weekends 4–6 h | Sleep 7 h is non-negotiable"),
    ("Status labels", "CONFIRMED = from official notification | HISTORICAL = last known cycle | TENTATIVE = expected pattern | NOT ANNOUNCED = check site"),
    ("Colour codes", "Green = P1/High/Eligible | Yellow = P2/Medium/Conditional | Red = P3/Low/Not eligible / Skip"),
    ("", ""),
    ("SHEET INDEX", ""),
]
sheets_idx = [
    ("01_Assessment", "Current career assessment – strengths, gaps, positioning"),
    ("02_Opportunities", "Strongest career opportunities ranked"),
    ("03_Companies", "Target companies (private) – careers pages, roles, fit"),
    ("04_Banking_IT", "Banking & financial-sector IT recruitments"),
    ("05_Defence_Govt_IT", "Defence, PSU, scientist & civilian govt IT routes"),
    ("06_Eligibility", "Eligibility comparison for a final-year B.E. CSE (IoT) student"),
    ("07_Syllabus_Matrix", "Subject vs exam overlap matrix"),
    ("08_Common_Syllabus", "Common Govt IT Foundation Syllabus + track-specific extras"),
    ("09_DSA_Roadmap", "DSA topic roadmap with patterns, counts, LeetCode links"),
    ("10_CS_Interview", "Core CS + web stack interview prep checklist"),
    ("11_Skill_Upgrades", "Skill ranking + selected 2–3 upgrades + flagship project"),
    ("12_Monthly_Roadmap", "Month-by-month Dec–Apr plan with weekly milestones"),
    ("13_Timetable", "Working day / weekend / exhausted-day schedules + targets"),
    ("14_Daily_Habit", "Daily habit tracker Dec 1 2026 – Apr 30 2027"),
    ("15_DSA_Tracker", "Problem-by-problem DSA log"),
    ("16_Tech_Skills", "Technical skills tracker"),
    ("17_Govt_Exam_Tracker", "Notification & application tracker"),
    ("18_Job_Tracker", "Job application pipeline tracker"),
    ("19_Job_Strategy", "Job hunting system, platforms, outreach templates"),
    ("20_Weekly_Dashboard", "Weekly performance dashboard (22 weeks)"),
    ("21_Mock_Tests", "Mock test score log"),
    ("22_Resources", "Curated learning resources (minimal)"),
    ("23_Final_Strategy", "Career tracks, career comparison, Top-5 govt targets, next steps"),
    ("24_Career_Dashboard", "Personal Career Dashboard – auto-calculated summary"),
]
r = 2
for k, v in lines + sheets_idx:
    ws.cell(row=r, column=1, value=k).font = Font(bold=True)
    ws.cell(row=r, column=2, value=v).alignment = Alignment(wrap_text=True)
    r += 1
ws.column_dimensions["A"].width = 24
ws.column_dimensions["B"].width = 110

# ---------------------------------------------------------------- 1. Assessment
sheet("01_Assessment", "1. Current Career Assessment",
      ["Area", "Current Level", "Evidence", "Market Value", "Gap / Risk", "Action"],
      [
          ["Full-stack web (React/Next/Node/Express)", "Strong (job-ready)", "4 internships, UIForge 2k+ users", "HIGH", "Need testing & production rigor shown on GitHub", "Add tests, CI, docs to 2 best repos"],
          ["Backend / APIs (Express, FastAPI, JWT, RBAC)", "Good", "ApplyFlow, LexNova, GoFloat", "HIGH", "Caching, queues, system design depth", "Redis + background jobs in flagship project"],
          ["Databases (Postgres, MySQL, Mongo, Drizzle)", "Good", "Projects", "HIGH", "SQL optimisation, indexing, transactions theory", "SQL 50 (LeetCode) + DBMS theory"],
          ["AI apps (RAG, Ollama, OpenRouter)", "Good – differentiator", "LexNova", "HIGH", "Evaluation, vector DB depth", "Keep as USP; integrate in flagship"],
          ["DSA (C++)", "Beginner–Intermediate", "Currently learning", "HIGH (OA/interviews)", "Biggest gap for product companies", "~6–10 problems/week, pattern-based"],
          ["Core CS (OS, CN, DBMS, OOP)", "Academic level", "B.E. syllabus", "HIGH (interviews + govt exams)", "Not interview-revised", "Shared prep for jobs + IBPS SO/NIC"],
          ["Aptitude / Reasoning / English", "Unknown – assess", "—", "MEDIUM (service cos, banking)", "Needed for IBPS/SBI/AFCAT/TCS-NQT", "Baseline mock in Week 1 Dec"],
          ["DevOps (Docker, CI/CD, Vercel, Linux)", "Fundamentals", "Deployments", "MEDIUM-HIGH", "No cloud cert / AWS depth", "Docker + GitHub Actions + AWS basics"],
          ["Embedded / Security (STM32, AES-GCM, ChaCha20)", "Project-level", "AUV project", "MEDIUM (defence/PSU)", "Niche; great story for DRDO/BEL/Navy interviews", "Write a proper README + 1-page writeup"],
          ["Entrepreneurship / Product", "Strong", "Founder UIForge", "HIGH (startups)", "Must quantify metrics on resume", "Resume bullets with numbers"],
          ["Academics", "CGPA ~7.0", "—", "—", "Many PSU/defence need 60% or first class: CGPA→% conversion matters (MU formula approx 7.1×CGPA+11 ≈ 60.7% — VERIFY with university)", "Keep CGPA ≥7 in final sems; get official conversion certificate"],
          ["Time", "Very constrained", "11 h internship + 7 h sleep", "—", "Burnout risk", "Minimum/normal/high day targets (sheet 13)"],
      ],
      [34, 20, 30, 18, 45, 42],
      note="Positioning: You are NOT a beginner. You are a full-stack + AI-app developer with real users and 4 internships. "
           "Your fastest route to a good job is product startups / mid-size product companies that value shipped work; DSA unlocks larger product companies.",
      tab="2E75B6")

# ---------------------------------------------------------------- 2. Opportunities
sheet("02_Opportunities", "2. Strongest Career Opportunities (ranked for YOU)",
      ["Rank", "Role", "Fit with your stack", "Hiring demand (freshers)", "Prep needed", "Verdict", "Why"],
      [
          [1, "Full Stack Developer (MERN/Next.js)", "Very high", "High", "Low–Medium", "P1", "Direct match to 4 internships + UIForge"],
          [2, "Backend Developer (Node/Python)", "High", "High", "Medium (system design, SQL)", "P1", "Express + FastAPI + Postgres already used"],
          [3, "AI Application Developer (LLM/RAG)", "High", "Growing fast", "Medium", "P1", "LexNova is a rare fresher differentiator"],
          [4, "Software Engineer (product co. SDE-1)", "Medium", "High but competitive", "High (DSA)", "P2", "Needs DSA level ~150–200 solved"],
          [5, "Frontend Developer", "Very high", "Medium", "Low", "P2", "Good fallback; narrower than full-stack"],
          [6, "Python Developer", "Medium-high", "Medium", "Low", "P2", "FastAPI + ApplyFlow"],
          [7, "DevOps / Cloud (entry)", "Medium", "Low for pure freshers", "Medium-High", "P3", "Better as add-on skill than target role"],
          [8, "QA Automation", "Medium", "Medium", "Low (Playwright)", "P3", "Backup only; under-uses your skills"],
          [9, "AppSec / Cybersecurity (entry)", "Medium", "Low for freshers", "High (certs)", "P3", "Long-term; relevant to defence/banking IT"],
      ],
      [6, 34, 18, 20, 24, 10, 50], tab="2E75B6")

# ---------------------------------------------------------------- 3. Companies
companies = [
    # name, careers, roles, skills, fresher, final-year, internship, prep, mode, tier
    ["Razorpay", "https://razorpay.com/jobs/", "SDE-1, Frontend, Backend", "DSA, JS/Go/Java, system basics", "Yes (campus/off-campus)", "Interns – yes", "Yes", "High", "Bengaluru, hybrid/office", "Product"],
    ["Zerodha", "https://zerodha.com/careers/", "Full-stack / backend devs", "Python/Go, strong projects", "Occasionally", "Check posting", "Rare", "High (project-heavy)", "Bengaluru, office", "Product"],
    ["Postman", "https://www.postman.com/company/careers/", "SDE, Frontend", "JS/TS, Node, APIs", "Yes (new grad roles)", "Check posting", "Yes", "High", "Bengaluru, hybrid", "Product"],
    ["BrowserStack", "https://www.browserstack.com/careers", "SDE, SDET", "DSA, JS/Ruby/Node", "Yes", "Yes (campus)", "Yes", "High", "Mumbai, office/hybrid", "Product (Mumbai!)"],
    ["Freshworks", "https://www.freshworks.com/company/careers/", "SDE, Frontend", "DSA, Ruby/Java/JS", "Yes", "Yes", "Yes", "Medium-High", "Chennai/Bengaluru, hybrid", "Product"],
    ["Zoho", "https://www.zoho.com/careers/", "Software Developer, Member Technical Staff", "C/C++/Java, DSA, aptitude", "Yes (off-campus drives)", "Yes", "Yes", "Medium", "Chennai, office", "Product"],
    ["Atlassian", "https://www.atlassian.com/company/careers", "Graduate SDE", "DSA, system design basics", "Yes (grad program)", "Yes", "Yes", "Very High", "Bengaluru, remote-friendly", "Product MNC"],
    ["Microsoft", "https://careers.microsoft.com/", "SWE (new grad), intern", "DSA strong, CS fundamentals", "Yes", "Yes", "Yes", "Very High", "Hyderabad/Bengaluru, hybrid", "Product MNC"],
    ["Google", "https://www.google.com/about/careers/applications/", "SWE (new grad)", "DSA very strong", "Yes", "Yes", "Yes (STEP for earlier years)", "Very High", "Bengaluru/Hyderabad", "Product MNC"],
    ["Amazon", "https://www.amazon.jobs/", "SDE-1, intern", "DSA, LPs", "Yes", "Yes", "Yes", "Very High", "Hyderabad/Bengaluru/Pune", "Product MNC"],
    ["JP Morgan Chase", "https://careers.jpmorgan.com/", "Software Engineer Program", "DSA, OOP, Java/Python", "Yes (Code for Good / campus)", "Yes", "Yes", "Medium-High", "Mumbai/Hyderabad/Bengaluru", "Fintech MNC (Mumbai)"],
    ["Morgan Stanley", "https://www.morganstanley.com/people-opportunities/students-graduates", "Technology Analyst", "DSA, OOP", "Yes", "Yes", "Yes", "High", "Mumbai/Bengaluru", "Fintech MNC (Mumbai)"],
    ["Deutsche Bank (DBOI)", "https://careers.db.com/", "Graduate Analyst – Tech", "DSA, Java/Python", "Yes", "Yes", "Yes", "High", "Pune/Mumbai/Bengaluru", "Fintech MNC"],
    ["Barclays", "https://search.jobs.barclays/", "Graduate Developer", "OOP, DSA", "Yes", "Yes", "Yes", "Medium-High", "Pune", "Fintech MNC"],
    ["Persistent Systems", "https://www.persistent.com/careers/", "Software Engineer", "Aptitude, coding, CS basics", "Yes", "Yes", "Yes", "Medium", "Pune/Nagpur/Hyderabad", "IT services+product eng"],
    ["Thoughtworks", "https://www.thoughtworks.com/careers", "Graduate Developer", "OOP, TDD, clean code", "Yes", "Yes", "Rare", "Medium-High", "Pune/Bengaluru/Hyderabad", "Consulting eng"],
    ["TCS (NQT – Digital/Prime)", "https://www.tcs.com/careers", "Ninja/Digital/Prime", "Aptitude + coding", "Yes", "Yes (final year)", "—", "Low-Medium", "Pan-India", "Service (backup)"],
    ["Infosys (SP/DSE)", "https://www.infosys.com/careers/", "Specialist Programmer, DSE", "DSA (HackWithInfy)", "Yes", "Yes", "Yes", "Medium", "Pan-India", "Service (higher bands)"],
    ["Accenture", "https://www.accenture.com/in-en/careers", "ASE / Advanced ASE", "Aptitude, coding", "Yes", "Yes", "—", "Low", "Pan-India", "Service (backup)"],
    ["Wellfound startups", "https://wellfound.com/", "Full-stack / AI engineer", "Your exact stack", "Yes", "Yes", "Yes", "Low-Medium", "Remote/hybrid", "Startups (best fit)"],
    ["Y Combinator startups (Work at a Startup)", "https://www.workatastartup.com/", "Full-stack / AI engineer", "TS, Next.js, Python, LLMs", "Some", "Some", "Yes", "Medium", "Remote/International", "International startups"],
    ["Turing / remote platforms", "https://www.turing.com/jobs", "Remote full-stack", "Strong projects, tests", "Rare for freshers", "No", "No", "Medium-High", "Remote", "Remote (later stage)"],
]
sheet("03_Companies", "3. Target Companies – Private IT",
      ["Company", "Careers page", "Relevant roles", "Required skills", "Fresher eligible", "Final-year can apply",
       "Internships", "Prep level", "Location / Mode", "Category", "Fit priority", "Status"],
      [c + [("P1" if c[7] in ("Low-Medium", "Medium", "Low") or "startup" in c[9].lower() else "P2"), "Not started"] for c in companies],
      [24, 40, 28, 26, 18, 16, 12, 14, 26, 20, 10, 14],
      note="No openings, salaries, or contacts are claimed here — careers pages only. Check each page weekly; roles open/close constantly. "
           "Mumbai-based picks: BrowserStack, JP Morgan, Morgan Stanley, plus many Mumbai startups on Wellfound/Instahyre.",
      tab="548235")

# ---------------------------------------------------------------- 4. Banking IT
banking = [
    ["IBPS SO – IT Officer (Scale I) [CRP SPL]", "IBPS (for participating PSBs)", "Specialist – IT", "Bank IT systems, networks, security, core banking support",
     "4-yr B.E./B.Tech in CS/CA/IT/ECE/E&TC/Electronics & Instrumentation; OR PG in those; OR graduate + DOEACC 'B' level. CSE (IoT) – likely accepted as CS stream but VERIFY",
     "No minimum % (historically)", "20–30 yrs (SC/ST +5, OBC-NCL +3, PwBD +10)",
     "Must hold degree on/before LAST DATE OF REGISTRATION (historical). Final-year students NOT eligible unless result declared before that date",
     "Prelims → Mains (Professional Knowledge) → Interview", "Prelims: English 50Q/25M, Reasoning 50Q/50M, Quant 50Q/50M (120 min). Mains: Professional Knowledge 60Q/60M (45 min)",
     "Moderate", "3–4 months", "Historically notified Jul–Aug; Prelims Nov–Dec; Mains Dec–Jan", "https://www.ibps.in/",
     "JMGS-I scale (approx ₹48,480 basic start, per 12th BPS — VERIFY)", "Promotion to Scale II/III; postings anywhere in India",
     "P1", "Your #1 banking target for the 2027 cycle IF your final result comes before registration closes (~Jul–Aug 2027)."],
    ["SBI Specialist Cadre Officer – IT (Asst Manager Systems / Deputy Manager etc.)", "State Bank of India", "Specialist – IT/Systems",
     "App dev, infra, security, data", "B.E./B.Tech CS/IT/ECE or MCA (post-specific)", "Post-specific (often 60%)", "Post-specific (often 21–30/32)",
     "Mostly graduates only; many posts need 2+ yrs experience", "Online test/shortlisting → Interview", "Professional knowledge + aptitude for some posts",
     "Moderate–Hard", "2–3 months", "Irregular; multiple advertisements per year", "https://sbi.co.in/web/careers",
     "MMGS-I/II/III per post", "Strong; IT dept based in Mumbai (Navi Mumbai GITC)",
     "P2", "Watch for fresher-eligible 'Assistant Manager (Systems)' posts; most others need experience."],
    ["RBI Grade B (DR) – General/DEPR/DSIM", "Reserve Bank of India", "General officer (NOT an IT role)", "Policy, regulation, supervision",
     "Graduate with 60% (General)", "60% graduation", "21–30 yrs", "Graduates; final year generally not eligible", "Phase I → Phase II → Interview",
     "GA, English, Quant, Reasoning, ESI, F&M", "Hard", "6–12 months", "Historically annual", "https://opportunities.rbi.org.in/",
     "Grade B pay (high)", "Excellent", "P3", "No IT pathway in Grade B General. Skip for now. Note CGPA 7 may be just around 60% — verify."],
    ["RBI Assistant", "Reserve Bank of India", "Clerical (NOT IT)", "Office/clerical work", "Graduate 50%", "50%", "20–28", "Graduates", "Prelims → Mains → LPT",
     "English, Reasoning, Quant, GA, Computer Knowledge", "Moderate", "3–4 months", "Irregular", "https://opportunities.rbi.org.in/",
     "Clerical scale", "Limited for tech career", "SKIP", "Not a tech career. Ignore."],
    ["RBI – Specialist/Lateral IT (e.g., Manager-Tech, contract IT posts)", "Reserve Bank of India / ReBIT", "IT specialist",
     "IT infra, cybersecurity", "B.E. CS/IT + experience", "Varies", "Varies", "Experience typically required", "Shortlisting → Interview",
     "—", "Hard", "—", "Irregular", "https://opportunities.rbi.org.in/", "Varies", "Good", "P3", "Long-term (after 2–3 yrs experience). Also see ReBIT (RBI's IT subsidiary) careers."],
    ["NABARD Grade A – Assistant Manager (Information Technology / Computer specialist)", "NABARD", "Specialist officer – IT (when advertised)",
     "Bank IT and digital initiatives", "B.E./B.Tech in CS/IT with specified % (historically 60%)", "Historically 60%", "21–30",
     "Graduates; final year usually not eligible", "Prelims → Mains → Interview", "Reasoning, English, Computer, Quant, GA, ESI-ARD + IT paper",
     "Hard", "4–6 months", "IT specialist posts NOT advertised every cycle", "https://www.nabard.org/careers-notices1.aspx?cid=693&id=26",
     "Grade A pay", "Good", "P3", "Only if IT stream advertised. Check each cycle."],
    ["SIDBI Grade A – General / IT stream", "SIDBI", "Officer; IT stream occasionally", "Development finance", "Graduation + specific %", "Varies",
     "21–28/30", "Graduates", "Online exam → Interview", "Aptitude + professional", "Hard", "4–6 months", "Irregular", "https://www.sidbi.in/en/careers",
     "Grade A pay", "Good", "P3", "Only when IT stream is advertised."],
    ["Other PSBs direct IT recruitment (Bank of Baroda, Canara, Union, PNB, IDBI)", "Individual banks", "IT officers / specialists",
     "IT, security, data", "B.E. CS/IT", "Varies", "Varies", "Often experience required", "Test/Interview", "Professional + aptitude",
     "Moderate", "—", "Irregular", "https://www.bankofbaroda.in/career", "Scale-based", "Good", "P2", "Bank of Baroda and IDBI have fresher-friendly specialist rounds at times; track monthly."],
    ["IDBI Bank / Exim / NHB specialist IT", "Various", "IT specialist", "—", "B.E. CS/IT", "Varies", "Varies", "Mostly graduates", "Varies", "Varies",
     "Moderate", "—", "Irregular", "https://www.idbibank.in/idbi-bank-careers-current-openings.aspx", "Varies", "Varies", "P3", "Opportunistic."],
]
sheet("04_Banking_IT", "4. Government Banking & Financial-Sector IT Opportunities",
      ["Exam / Recruitment", "Organisation", "Role type", "Nature of work", "Degree / branch", "Min marks", "Age limit & relaxation",
       "Final-year eligibility", "Selection process", "Exam structure / syllabus", "Difficulty", "Prep duration", "Typical cycle (HISTORICAL)",
       "Official site", "Pay (verify)", "Growth / posting", "Priority", "Recommendation"],
      banking,
      [30, 18, 18, 24, 36, 14, 20, 32, 22, 38, 12, 12, 26, 32, 22, 22, 10, 40],
      note=VERIFY + " KEY POINT: Most banking specialist recruitments require the degree to be COMPLETED by the application closing date. "
           "Your first realistic banking window is the mid-2027 IBPS SO cycle, contingent on your final result date.",
      tab="BF8F00")

# ---------------------------------------------------------------- 5. Defence / Govt IT
defence = [
    ["DRDO Scientist 'B' (via RAC)", "Research/Scientist", "DRDO / RAC", "CSE generally accepted (CS discipline); IoT specialisation – VERIFY discipline mapping",
     "Usually degree needed by closing date; GATE score mandatory", "Yes – valid GATE CS score", "≤28 (Gen), OBC +3, SC/ST +5 (historical)",
     "GATE score shortlist → Interview", "GATE CS syllabus", "None separately", "—", "Very Hard", "Irregular RAC advertisements",
     "https://rac.gov.in/", "Level 10 (7th CPC)", "Excellent (Scientist C, D, ...)", "P2", "Needs GATE CS (2028 attempt realistic). Long-term target."],
    ["DRDO CEPTAM – STA-B (Computer Science)", "Civilian technical", "DRDO CEPTAM", "Requires B.Sc (CS) or Diploma in CS – B.E. NOT the listed qualification in past cycles; VERIFY",
     "Must hold qualification by closing date", "No", "18–28", "Tier I CBT → Tier II", "CS technical + aptitude", "Yes", "—", "Moderate", "Irregular (last major ~2022)",
     "https://www.drdo.gov.in/drdo/ceptam", "Level 6", "Moderate", "P3", "Likely ineligible/under-utilises degree. Low priority."],
    ["Indian Army – Technical Graduate Course (TGC)", "Uniformed commissioned officer (Permanent Commission)", "Indian Army", "CSE/IT branch slots exist (Computer Science); VERIFY IoT acceptance",
     "YES – final-year students may apply (degree by commencement of training)", "No", "20–27 (historical)", "Shortlisting by marks → SSB (5 days) → Medical", "Engineering marks; SSB tests",
     "OIR, PPDT, psych, GTO", "Army medical standards", "Hard (SSB)", "Twice a year (Jan & Jul courses)", "https://joinindianarmy.nic.in/",
     "Lt pay Level 10 + MSP", "Excellent; Corps of Signals/EME for tech", "P1", "One of the few routes OPEN to you as a final-year student. Strong candidate."],
    ["Indian Army – SSC (Tech) Men/Women", "Uniformed commissioned officer (Short Service)", "Indian Army", "CSE / IT accepted historically",
     "YES – final-year eligible", "No", "20–27", "Shortlist → SSB → Medical", "—", "SSB", "Army medical", "Hard (SSB)", "Twice a year",
     "https://joinindianarmy.nic.in/", "Level 10", "10 yrs (+4 extension), PC option", "P1", "Apply alongside TGC."],
    ["Indian Navy – SSC Executive (Information Technology)", "Uniformed commissioned officer", "Indian Navy", "B.E./B.Tech CS/CSE/IT/Software etc. with ~60% aggregate (historical)",
     "Final-year: VERIFY (Navy often allows if marks till last semester meet %)", "No", "~20–24 (born within a window, check notification)", "Shortlist on marks → SSB → Medical",
     "—", "SSB", "Navy medical", "Hard", "Twice a year (Jun/Jan courses)", "https://www.joinindiannavy.gov.in/",
     "Sub-Lt Level 10", "Good", "CONDITIONAL", "CGPA 7 ≈ 60.7% (MU formula) is borderline vs 60% cutoff — VERIFY conversion."],
    ["Indian Air Force – AFCAT (Ground Duty Technical – Electronics)", "Uniformed commissioned officer", "Indian Air Force", "AE(L) historically lists Computer Engg/CSE among accepted; VERIFY",
     "YES – final-year students eligible (historically)", "No", "20–26 (Ground Duty Tech)", "AFCAT exam + EKT → AFSB → Medical", "AFCAT: Verbal, Numerical, Reasoning, GA, Military aptitude; EKT: electronics/CS-related",
     "Yes", "IAF medical", "Hard", "Twice a year (Feb & Aug exam cycles)", "https://afcat.cdac.in/",
     "Flying Officer Level 10", "Good", "P1", "AFCAT 01/2027 likely notified ~Nov–Dec 2026 — CHECK NOW."],
    ["Indian Navy civilian (Tradesman/Chargeman/INCET)", "Civilian technical", "Indian Navy", "Mostly diploma/ITI/B.Sc posts", "Varies", "No", "18–25", "CBT", "—", "—", "—", "Easy–Moderate",
     "Irregular", "https://www.joinindiannavy.gov.in/", "Level 2–6", "Limited", "SKIP", "Below your qualification."],
    ["BEL – Probationary Engineer (Computer Science)", "PSU (defence industry)", "Bharat Electronics Ltd", "B.E. CS with first class (historically)",
     "Degree completion required by closing date (historical)", "No (own CBT)", "≤25 (Gen)", "CBT → Interview", "CS technical + aptitude", "Yes",
     "—", "Hard", "Irregular", "https://bel-india.in/job-notifications/", "E-II scale", "Strong PSU career", "P2", "Watch for 2027 drive after graduation."],
    ["BEL – Trainee / Project Engineer (contract)", "PSU contract", "BEL", "B.E. CS with 55% (historical)", "Graduates", "No", "Trainee ≤28 / Project ≤32",
     "Written/interview", "Technical", "—", "—", "Moderate", "Frequent (unit-wise)", "https://bel-india.in/job-notifications/", "Fixed contract pay", "Contract 2–4 yrs",
     "P2", "Easy entry after graduation; good defence-industry experience."],
    ["ECIL – Graduate Engineer Trainee / Technical Officer (contract)", "PSU (DAE)", "ECIL", "B.E. CSE accepted for CS posts (historical); GATE sometimes used",
     "Graduates", "Sometimes", "≤25–30", "CBT/GATE → Interview", "Technical", "—", "—", "Moderate", "Irregular", "https://www.ecil.co.in/jobs.html",
     "PSU / contract", "Moderate", "P2", "Contract Technical Officer posts frequent after graduation."],
    ["C-DAC – Project Engineer / Project Associate", "Govt R&D society (MeitY)", "C-DAC", "B.E. CS/IT with first class/55%+ (post-specific)",
     "Graduates (some ads allow 'result awaited' — VERIFY)", "No", "≤35 (PE)", "Shortlist → Written/Interview", "CS core + domain", "—", "—", "Moderate",
     "Frequent, centre-wise (Mumbai centre at Kharghar/Juhu)", "https://careers.cdac.in/", "Contract (consolidated pay)", "Good R&D exposure", "P1",
     "Very realistic: matches full-stack/security skills; Mumbai centres exist."],
    ["NIC – Scientist 'B' (via NIELIT exam)", "Civilian Group A", "NIC / MeitY", "B.E./B.Tech CS/IT/ECE etc. (historical); CSE accepted",
     "Graduates (final-year not eligible historically)", "No (own exam in 2020/2023 cycles)", "≤30 (Gen)", "Written exam → Interview", "CS technical (~80%) + aptitude",
     "Yes", "—", "Hard", "Irregular (2020, 2023)", "https://www.calicut.nielit.in/nic23/", "Level 10", "Excellent; central govt IT", "P1",
     "Top civilian IT target. Common syllabus applies directly."],
    ["NIC – Scientific/Technical Assistant 'A'", "Civilian Group B", "NIC / MeitY", "B.E./B.Tech or MCA/M.Sc in CS/IT (historical)", "Graduates", "No", "≤30",
     "Written exam", "CS technical + aptitude", "Yes", "—", "Moderate", "Irregular", "https://www.nic.gov.in/", "Level 6", "Good", "P1", "Same exam prep as Scientist B."],
    ["NIELIT – Scientist / Technical posts", "Civilian", "NIELIT", "B.E. CS/IT", "Graduates", "Sometimes", "Varies", "Written/Interview", "CS", "—", "—", "Moderate",
     "Irregular", "https://www.nielit.gov.in/", "Level 6–10", "Moderate", "P2", "Track alongside NIC."],
    ["CERT-In / NCIIPC / I4C cyber roles", "Civilian cyber", "MeitY / NTRO / MHA", "B.E. CS + security skills", "Graduates (often experience)", "Sometimes", "Varies",
     "Shortlist → Interview", "Security", "—", "—", "Hard", "Irregular", "https://www.cert-in.org.in/", "Varies (often contract)", "Specialised", "P3",
     "Long-term cyber pathway after experience."],
    ["ISRO – Scientist/Engineer 'SC' (Computer Science)", "Research/Scientist", "ISRO (ICRB)", "B.E. CS with 65% / CGPA 6.84 (historical)", "Final-year allowed in some cycles — VERIFY",
     "No (own exam)", "≤28", "Written → Interview", "CS core (GATE-like)", "—", "—", "Very Hard", "Irregular", "https://www.isro.gov.in/Careers.html",
     "Level 10", "Excellent", "P2", "Same GATE-CS preparation is reusable."],
    ["GATE CS 2027 / 2028", "Exam (gateway)", "IITs (rotating organiser)", "Final-year B.E. eligible", "YES – final-year (3rd yr+) eligible", "—", "No age limit",
     "Single CBT; score valid 3 years", "GATE CS syllabus + GA", "GA section (15 marks)", "—", "Hard", "GATE 2027: exam Feb 2027; applications ~Aug–Oct 2026 (LIKELY CLOSED – VERIFY on official portal)",
     "https://gate2027.iitg.ac.in/", "—", "Unlocks DRDO/PSUs/M.Tech", "P2",
     "If GATE 2027 registration missed, plan GATE 2028 (apply ~Aug–Sep 2027). Verify the organising IIT/URL for each year."],
]
sheet("05_Defence_Govt_IT", "5. Defence, PSU, Scientist & Government Civilian IT Opportunities",
      ["Opportunity", "Category", "Organisation", "Is CSE (IoT) accepted?", "Final-year can apply? / Graduation stage", "GATE needed", "Age limit (historical)",
       "Selection process", "Written syllabus", "Aptitude", "Physical / Medical", "Difficulty", "Typical cycle (HISTORICAL)", "Official link",
       "Pay (7th CPC level, verify)", "Career progression", "Priority", "Recommendation"],
      defence,
      [34, 22, 18, 36, 34, 14, 18, 28, 26, 10, 16, 12, 30, 34, 18, 22, 12, 44],
      note=VERIFY + " The IoT specialisation is NOT always listed by name; confirm that 'Computer Science & Engineering (IoT)' maps to the eligible "
           "discipline (ask your college for a 'branch equivalence' letter if needed).",
      tab="C00000")

# ---------------------------------------------------------------- 6. Eligibility
sheet("06_Eligibility", "6. Eligibility Comparison – You as final-year (grad 2027), CGPA ~7, Mumbai",
      ["Target", "Degree OK?", "Final-year allowed?", "Marks condition", "Your status now (Nov 2026)", "Earliest realistic window", "Missing info to confirm"],
      [
          ["Indian Army TGC", "Likely (CS)", "YES", "None (marks-based shortlist)", "LIKELY", "Next TGC notification (Apr/Oct pattern)", "IoT branch equivalence, age DOB window"],
          ["Indian Army SSC Tech", "Likely (CS)", "YES", "None", "LIKELY", "Next SSC Tech notification", "Branch mapping list"],
          ["IAF AFCAT – Ground Duty Tech", "Likely (CSE in AE(L) list historically)", "YES", "60% in degree (historical)", "CONDITIONAL", "AFCAT 01/2027", "CGPA→% conversion; branch list"],
          ["Navy SSC IT", "YES (CS/IT)", "Verify", "60% aggregate (historical)", "CONDITIONAL", "Next SSC notification", "% conversion; final-year clause"],
          ["GATE CS", "YES", "YES", "None", "ELIGIBLE", "GATE 2028 (if 2027 missed)", "Was GATE 2027 registration done?"],
          ["IBPS SO IT", "YES (CS listed)", "NO (degree by reg. close)", "None", "NOT ELIGIBLE", "IBPS SO cycle mid-2027 (if result declared by then)", "University result date"],
          ["SBI SCO IT", "YES", "NO", "Post-specific", "NOT ELIGIBLE", "After graduation", "Post-wise experience clause"],
          ["NIC Scientist B / STA-A", "YES", "NO (historically)", "None", "NOT ELIGIBLE", "Next NIC drive after graduation", "Notification timing"],
          ["C-DAC Project Engineer", "YES", "Mostly NO", "55%/first class (post-wise)", "NOT ELIGIBLE", "Immediately after result (mid-2027)", "Some ads accept 'result awaited'"],
          ["BEL PE / Trainee Engineer", "YES", "NO", "First class / 55%", "NOT ELIGIBLE", "After graduation", "—"],
          ["DRDO Scientist B", "YES (CS)", "Usually NO", "GATE score + First class", "NOT ELIGIBLE", "With GATE 2028 score", "GATE score"],
          ["ISRO Scientist SC", "YES", "Verify", "65% / 6.84 CGPA", "CONDITIONAL", "Next ICRB notification", "Final-year clause"],
          ["Private companies (campus/off-campus 2027 batch)", "YES", "YES", "Often 60%/6.0 CGPA, no active backlogs", "ELIGIBLE", "NOW", "Company cutoffs vary"],
      ],
      [30, 22, 22, 26, 22, 34, 36],
      note="ELIGIBLE / LIKELY / CONDITIONAL / NOT ELIGIBLE (yet). Final-year students cannot apply to most civilian/banking posts — the uniformed "
           "officer entries (TGC, SSC Tech, AFCAT) and GATE are the exceptions. Everything here must be re-verified against the live notification.",
      tab="7030A0")

# ---------------------------------------------------------------- 7. Syllabus Matrix
exams = ["Private SDE interviews", "IBPS SO IT", "SBI SCO IT", "NIC Sci-B/STA", "GATE CS / DRDO / ISRO", "C-DAC/BEL/ECIL", "AFCAT / EKT", "TCS-NQT etc."]
S, P, N = "●", "◐", "—"
matrix = [
    ["Quantitative Aptitude", N, S, P, P, P, P, S, S, "Partial overlap (banking = speed arithmetic; GATE GA = lighter)", "Percentages, ratios, SI/CI, DI, P&L, TSD, number series", "HIGH", "Medium–High"],
    ["Reasoning Ability", N, S, P, P, P, P, S, S, "Partial overlap", "Puzzles, seating, syllogism, coding-decoding, blood relations", "HIGH", "Medium–High"],
    ["English Language", N, S, P, P, P, N, S, S, "Partial overlap", "RC, cloze, error spotting, para jumbles, vocab", "MEDIUM", "Medium"],
    ["General Awareness", N, N, P, N, N, N, S, N, "Different (Banking/defence specific)", "Current affairs, banking awareness, defence", "LOW", "Light"],
    ["Computer Awareness", N, S, P, P, N, P, P, S, "Mostly identical at basic level", "Hardware, software, MS Office, internet, shortcuts", "LOW", "Light"],
    ["Programming & Data Structures", S, S, S, S, S, S, P, S, "Partial overlap (interviews = coding; govt = MCQ theory)", "C/C++ pointers, arrays, LL, stacks, trees, hashing", "HIGH", "Deep"],
    ["Algorithms (DSA)", S, P, P, S, S, S, N, S, "Partial overlap", "Sorting, searching, greedy, DP, graphs, complexity", "HIGH", "Deep"],
    ["DBMS & SQL", S, S, S, S, S, S, N, P, "Largely identical concepts", "ER, normalisation, SQL, transactions, indexing, concurrency", "HIGH", "Deep"],
    ["Operating Systems", S, S, S, S, S, S, N, P, "Largely identical", "Processes, threads, scheduling, deadlock, memory, paging", "HIGH", "Deep"],
    ["Computer Networks", S, S, S, S, S, S, P, P, "Largely identical", "OSI/TCP-IP, IP addressing/subnetting, TCP/UDP, DNS, HTTP, routing", "HIGH", "Deep"],
    ["Software Engineering", P, S, P, S, N, P, N, N, "Partial overlap", "SDLC models, testing, UML, COCOMO, agile", "MEDIUM", "Medium"],
    ["OOP", S, S, S, S, P, S, N, S, "Identical concepts", "4 pillars, C++ specifics, virtual functions, SOLID", "HIGH", "Medium"],
    ["Digital Logic", N, P, N, S, S, P, S, N, "Partial (GATE deeper)", "Boolean algebra, K-maps, combinational/sequential circuits", "MEDIUM", "Medium"],
    ["Computer Organisation & Architecture", N, P, N, S, S, P, P, N, "Partial", "Pipelining, cache, addressing modes, memory hierarchy", "MEDIUM", "Medium"],
    ["Cybersecurity / Info Security", P, S, S, S, N, P, N, N, "Partial", "Crypto basics, firewall, attacks, OWASP, PKI", "MEDIUM", "Medium"],
    ["Data Warehousing / Data Mining", N, S, P, P, N, N, N, N, "Banking-specific", "OLAP, ETL, schema types", "LOW", "Light"],
    ["Engineering Mathematics", N, N, N, P, S, P, P, N, "GATE-specific", "Discrete maths, linear algebra, probability, calculus", "MEDIUM", "Deep (GATE only)"],
    ["Theory of Computation & Compiler Design", N, N, N, P, S, N, N, N, "GATE-specific", "Automata, regex, CFG, parsing", "LOW (until GATE)", "Deep (GATE only)"],
    ["Web / Internet technologies", S, P, P, P, N, P, N, N, "Different depth", "HTTP, HTML, REST, web security", "HIGH (jobs)", "Already strong"],
    ["System Design (basic)", S, N, P, N, N, P, N, N, "Private-only", "Scalability, caching, load balancers, DB choice", "MEDIUM", "Medium"],
]
ws, hr = sheet("07_Syllabus_Matrix", "7. Syllabus Comparison Matrix  (● required  ◐ partial/light  — not required)",
               ["Subject"] + exams + ["Overlap type", "Important topics", "Priority", "Depth"],
               matrix, [30] + [13] * len(exams) + [34, 46, 12, 16], tab="7030A0")
for row in ws.iter_rows(min_row=hr + 1, max_row=hr + len(matrix), min_col=2, max_col=1 + len(exams)):
    for c in row:
        c.alignment = Alignment(horizontal="center", vertical="center")
        if c.value == S:
            c.fill = PatternFill("solid", fgColor="A9D08E")
        elif c.value == P:
            c.fill = PatternFill("solid", fgColor="FFE699")

# ---------------------------------------------------------------- 8. Common Syllabus
sheet("08_Common_Syllabus", "8. Common Government IT Exam Foundation Syllabus (prepare once, reuse)",
      ["Layer", "Subject", "Topics", "Reused in", "Hours (Dec–Apr)", "Primary resource", "Status"],
      [
          ["FOUNDATION (core)", "DBMS + SQL", "ER, keys, normalisation (1NF–BCNF), SQL joins/group by/subqueries, transactions/ACID, concurrency, indexing (B+ tree)", "Jobs, IBPS SO, SBI, NIC, GATE, C-DAC/BEL", 20, "GFG DBMS notes + LeetCode SQL 50", "Not started"],
          ["FOUNDATION (core)", "Operating Systems", "Processes/threads, scheduling, synchronisation, deadlocks, memory mgmt, paging, virtual memory, file systems", "Jobs, IBPS SO, NIC, GATE, PSUs", 20, "Galvin (selective) / Gate Smashers OS", "Not started"],
          ["FOUNDATION (core)", "Computer Networks", "OSI/TCP-IP, IPv4 subnetting, TCP vs UDP, congestion/flow control, DNS, HTTP/HTTPS, routing basics, network devices", "Jobs, IBPS SO, SBI, NIC, GATE, AFCAT EKT", 20, "Kurose-Ross (selective) / Gate Smashers CN", "Not started"],
          ["FOUNDATION (core)", "Programming, DS & OOP (C/C++)", "Pointers, arrays, strings, LL, stack, queue, trees, hashing, OOP pillars, C++ virtual/inheritance", "All", "via DSA plan", "Striver A2Z / LeetCode", "In progress"],
          ["FOUNDATION (core)", "Software Engineering", "SDLC models, testing levels/types, UML, cohesion/coupling, COCOMO basics, Agile", "IBPS SO, NIC, C-DAC", 6, "GFG SE notes", "Not started"],
          ["FOUNDATION (core)", "Information Security", "CIA triad, symmetric/asymmetric crypto, hashing, digital signatures, PKI, firewalls, IDS, common attacks, OWASP Top 10", "IBPS SO, SBI, NIC, Jobs", 8, "OWASP + your AES-GCM project", "Not started"],
          ["FOUNDATION (aptitude)", "Quant + Reasoning + English", "Arithmetic, DI, puzzles, seating, syllogism, RC, error spotting", "IBPS SO, AFCAT, TCS/Accenture/Infosys tests, NIC", 45, "Adda247/Oliveboard free mocks; IndiaBix", "Not started"],
          ["TRACK: Banking IT", "Banking-specific IT", "Data warehousing, core banking concepts, payment systems (UPI/NEFT/RTGS), banking awareness basics", "IBPS SO Mains, SBI", "Later (May–Jul 2027)", "IBPS SO IT PK guides", "Deferred"],
          ["TRACK: GATE/DRDO/ISRO", "GATE-only subjects", "Engineering maths, discrete maths, TOC, compiler design, digital logic (deep), COA (deep)", "GATE, DRDO via GATE, ISRO", "From Jun 2027", "NPTEL + GATE PYQs", "Deferred"],
          ["TRACK: Defence officer", "AFCAT/SSB", "Military aptitude, GA, current affairs, SSB psychology tests, interview, physical fitness", "AFCAT, TGC, SSC Tech, Navy", "As notified", "Official AFCAT pattern + SSB guides", "Deferred"],
          ["TRACK: NIC / civilian IT", "NIC-specific", "Data structures MCQs, IT laws (IT Act basics), e-governance awareness", "NIC Sci-B, STA-A, NIELIT", "Light", "NIC previous papers", "Deferred"],
      ],
      [22, 28, 70, 34, 14, 32, 14],
      note="Rule: in Dec–Apr only study the FOUNDATION layer. It directly doubles as private-job interview prep (DBMS/OS/CN/OOP). Track-specific subjects start only when an exam you are eligible for is notified.",
      tab="7030A0")

# ---------------------------------------------------------------- 9. DSA Roadmap
LC = "https://leetcode.com/problems/"
dsa = [
    [1, "C++ fundamentals & STL", "Beginner", "Syntax, references, pointers, vector, string, map/unordered_map, set, pair, sort, lambdas", "STL usage", 10, "Dec W1", f"{LC}two-sum/", "Must", "Write STL cheat-sheet"],
    [2, "Time & space complexity", "Beginner", "Big-O, recursion complexity, amortised", "Estimation from constraints", 0, "Dec W1", "", "Must", "Annotate every solution"],
    [3, "Arrays", "Beginner", "Prefix sums, Kadane, in-place ops", "Prefix sum, Kadane", 12, "Dec W2", f"{LC}maximum-subarray/", "Very High", "Redo 3 hardest at W+1, W+3"],
    [4, "Strings", "Beginner", "Frequency counting, palindromes, anagrams", "Counting, two-ends", 8, "Dec W2–3", f"{LC}valid-anagram/", "High", "Spaced repetition"],
    [5, "Hashing", "Beginner", "Hash maps/sets, counting", "Complement lookup, frequency", 8, "Dec W3", f"{LC}group-anagrams/", "Very High", ""],
    [6, "Two pointers", "Beginner–Int", "Sorted array pairs, partitioning", "Opposite ends, fast/slow", 8, "Dec W4", f"{LC}3sum/", "Very High", ""],
    [7, "Sliding window", "Intermediate", "Fixed/variable window", "Expand-shrink", 8, "Jan W1", f"{LC}longest-substring-without-repeating-characters/", "Very High", ""],
    [8, "Searching & sorting", "Beginner", "Merge/quick sort, counting sort", "Custom comparators", 5, "Jan W1", f"{LC}sort-colors/", "Medium", ""],
    [9, "Binary search", "Intermediate", "On index and on answer", "Lower/upper bound, search on answer", 10, "Jan W2", f"{LC}koko-eating-bananas/", "Very High", ""],
    [10, "Recursion & backtracking", "Intermediate", "Subsets, permutations, combinations", "Pick/not-pick", 10, "Jan W3", f"{LC}subsets/", "High", ""],
    [11, "Linked lists", "Beginner–Int", "Reverse, merge, cycle, middle", "Fast/slow pointers, dummy node", 10, "Jan W4", f"{LC}reverse-linked-list/", "High", ""],
    [12, "Stacks & queues", "Intermediate", "Monotonic stack, valid parentheses", "Monotonic stack/queue", 10, "Feb W1", f"{LC}daily-temperatures/", "High", ""],
    [13, "Trees & BST", "Intermediate", "Traversals, height, LCA, BST ops", "DFS/BFS, recursion on trees", 15, "Feb W2–3", f"{LC}binary-tree-level-order-traversal/", "Very High", ""],
    [14, "Heaps / priority queue", "Intermediate", "Top-K, merge K lists", "Min/max heap", 7, "Feb W4", f"{LC}kth-largest-element-in-an-array/", "High", ""],
    [15, "Greedy", "Intermediate", "Intervals, scheduling", "Sort + greedy choice", 7, "Mar W1", f"{LC}merge-intervals/", "High", ""],
    [16, "Graphs", "Int–Adv", "BFS/DFS, islands, topo sort, Dijkstra, union-find", "Grid BFS, topo sort, DSU", 15, "Mar W2–3", f"{LC}number-of-islands/", "Very High", ""],
    [17, "Dynamic programming", "Advanced", "1D, 2D, knapsack, LIS, LCS", "Memo → tabulation", 18, "Mar W4–Apr W2", f"{LC}climbing-stairs/", "Very High", ""],
    [18, "Bit manipulation", "Intermediate", "XOR tricks, masks", "XOR, bit counting", 4, "Apr W2", f"{LC}single-number/", "Medium", ""],
    [19, "Tries & advanced", "Advanced", "Trie, (segment tree optional)", "Prefix search", 3, "Apr W3", f"{LC}implement-trie-prefix-tree/", "Low–Medium", "Optional"],
]
ws, hr = sheet("09_DSA_Roadmap", "9. DSA Complete Learning Roadmap (C++) — target ≈ 170 quality problems by 30 Apr 2027",
               ["#", "Topic", "Level", "Concepts", "Key patterns", "Problems", "Scheduled", "Starter LeetCode link", "Interview relevance", "Revision note"],
               dsa, [5, 26, 14, 46, 30, 10, 14, 52, 16, 28],
               note="Pace: ~6 problems/week (minimum) to ~10/week (high). Use Striver A2Z / NeetCode 150 as the problem list. "
                    "Revision: re-solve each problem marked 'hard for me' after 3 days, 1 week and 3 weeks. Understanding > count.",
               tab="ED7D31")
total_row = hr + len(dsa) + 1
ws.cell(row=total_row, column=2, value="TOTAL").font = Font(bold=True)
ws.cell(row=total_row, column=6, value=f"=SUM(F{hr+1}:F{hr+len(dsa)})").font = Font(bold=True)

# ---------------------------------------------------------------- 10. CS interview
sheet("10_CS_Interview", "10. Core CS & Web-Stack Interview Preparation Checklist",
      ["Area", "Must-know topics", "Typical questions", "Month", "Done?"],
      [
          ["C++", "Pointers vs references, STL internals, const, smart pointers, virtual functions/vtable, RAII", "Explain vtable; vector vs list; unique_ptr vs shared_ptr", "Dec", "No"],
          ["OOP", "Encapsulation, abstraction, inheritance, polymorphism, SOLID, composition vs inheritance", "Overloading vs overriding; abstract class vs interface", "Dec–Jan", "No"],
          ["DBMS & SQL", "Normalisation, indexing, ACID, isolation levels, joins, window functions", "Nth highest salary; why index slows writes; deadlock in DB", "Jan", "No"],
          ["Operating Systems", "Process vs thread, scheduling, deadlock, paging, mutex vs semaphore", "What happens on context switch? Thrashing?", "Feb", "No"],
          ["Computer Networks", "TCP handshake, HTTP/HTTPS/TLS, DNS, CORS, cookies vs tokens", "What happens when you type a URL?", "Feb", "No"],
          ["JavaScript / TypeScript", "Event loop, closures, this, promises/async, prototypes, generics, utility types, narrowing", "Output-prediction questions; debounce/throttle implementation", "Jan", "No"],
          ["React / Next.js", "Reconciliation, hooks rules, memoisation, state mgmt, SSR/SSG/ISR, App Router, server components, caching", "useEffect pitfalls; when to use server components", "Jan–Feb", "No"],
          ["Node.js / Express", "Event loop phases, streams, middleware, error handling, clustering, rate-limiting", "How does Node handle concurrency?", "Feb", "No"],
          ["REST & Auth", "REST principles, status codes, idempotency, pagination, JWT vs sessions, refresh tokens, OAuth2, RBAC", "Design auth for a multi-role app (use your RBAC experience)", "Feb", "No"],
          ["System design (fresher)", "Client-server, load balancer, caching, DB replication/sharding basics, queues, CDN, URL shortener, rate limiter", "Design URL shortener; design a notification system", "Mar", "No"],
          ["Project deep-dive", "Architecture, trade-offs, metrics, failures, what you'd change for UIForge, LexNova, ApplyFlow, AUV", "Walk me through your hardest bug", "Mar–Apr", "No"],
          ["Behavioural", "STAR stories: leadership (UIForge founder), conflict, failure, deadline", "Tell me about yourself (90-sec version)", "Mar", "No"],
      ],
      [24, 60, 50, 10, 8], tab="ED7D31")

# ---------------------------------------------------------------- 11. Skills
sheet("11_Skill_Upgrades", "11. Technical Skills to Upgrade (ranked) — pick max 3",
      ["Skill", "Hiring demand (1-5)", "Relevance to you (1-5)", "Time cost (5=low)", "Interview weight (1-5)", "Long-term value (1-5)", "Score", "Decision"],
      [[s, a, b, c, d, e, f"=SUM(B{i}:F{i})", dec] for i, (s, a, b, c, d, e, dec) in enumerate([
          ("System design fundamentals", 5, 5, 3, 5, 5, "SELECTED #1"),
          ("PostgreSQL depth + SQL optimisation", 5, 5, 4, 5, 5, "SELECTED #2"),
          ("Docker + CI/CD (GitHub Actions) + AWS basics", 5, 4, 3, 4, 5, "SELECTED #3"),
          ("Redis & caching", 4, 5, 5, 4, 4, "Inside flagship project"),
          ("Testing (Vitest + Playwright)", 4, 5, 4, 3, 4, "Inside flagship project"),
          ("TypeScript advanced", 4, 5, 4, 3, 4, "Learn while building"),
          ("AI integration / RAG (advanced)", 4, 5, 3, 3, 5, "Keep as USP (already have)"),
          ("Next.js advanced", 4, 5, 4, 3, 3, "Learn while building"),
          ("Security fundamentals (OWASP)", 3, 4, 4, 3, 5, "Light — overlaps govt syllabus"),
          ("Python backend (FastAPI depth)", 3, 4, 4, 3, 4, "Already have"),
          ("Cybersecurity (certs)", 3, 3, 2, 2, 4, "Post-April"),
          ("Azure", 3, 2, 3, 2, 3, "Skip (AWS chosen)"),
      ], start=5)],
      [40, 14, 14, 14, 14, 14, 10, 30],
      note="FLAGSHIP PROJECT (Dec–Feb): 'HireTrack AI' — evolve ApplyFlow into a production-grade job-application platform: Next.js + TypeScript frontend, "
           "Node/Express (or FastAPI) API, PostgreSQL (indexed, migrations via Drizzle), Redis cache + BullMQ job queue for scheduled emails, "
           "RAG-based resume↔JD matching & cover-letter drafts, JWT + RBAC, Vitest + Playwright tests, Docker Compose, GitHub Actions CI, deployed on AWS (EC2/ECS) or Vercel+Render. "
           "It showcases all 3 upgrades AND you use it for your own job hunt (dogfooding = great interview story).",
      tab="548235")

# ---------------------------------------------------------------- 12. Monthly Roadmap
monthly = [
    ["Dec 2026", "Foundation & assessment", "W1: baseline DSA + aptitude mock; C++ STL; resume v1\nW2: arrays/strings; LinkedIn rewrite\nW3: hashing; DBMS start; HireTrack design doc\nW4: two pointers; target list of 40 companies",
     "C++, OOP, DBMS (start)", "25–30 (C++ basics, arrays, strings, hashing, 2-ptr)", "DBMS, Quant (arithmetic basics)", "1 aptitude baseline + 1 CS MCQ", "10 high-quality (startups + campus)", "Design doc + repo + DB schema", "Resume v1 live; 30 problems; AFCAT/TGC notifications checked"],
    ["Jan 2027", "Technical preparation", "W1: sliding window, sorting; JS/TS deep dive\nW2: binary search; SQL 50 (half)\nW3: recursion/backtracking; HireTrack backend + Redis\nW4: linked lists; reasoning puzzles",
     "JS/TS, SQL, Postgres, Redis", "35 (cum ~65)", "DBMS done, Reasoning start, OS start", "2 aptitude + 2 CS MCQ", "25 (5–7/week)", "Backend API + auth + queue working", "65 problems; DBMS complete; 25 applications; 2+ OAs"],
    ["Feb 2027", "Interview & exam prep", "W1: stacks/queues; OS\nW2: trees; CN\nW3: trees/BST; HireTrack RAG + tests\nW4: heaps; deploy + CI/CD; 2 mock interviews",
     "OS, CN, Node, React/Next, Docker, CI", "35 (cum ~100)", "OS + CN, English", "3 aptitude + 2 CS + 2 mock interviews", "30 (7–8/week) + referrals", "HireTrack v1 deployed with README, tests, CI badge", "100 problems; project live; 1+ interview calls"],
    ["Mar 2027", "Placement & competitive", "W1: greedy; system design basics\nW2: graphs; project deep-dive stories\nW3: graphs; SE + security\nW4: DP start; mock interviews",
     "System design, SE, Security", "35 (cum ~135)", "SE, Info security, full-length aptitude mocks", "4 aptitude/sectional + 4 mock interviews", "30 + follow-ups", "v1.1 polish, blog post/LinkedIn write-up", "135 problems; 4 mocks; active interview pipeline"],
    ["Apr 2027", "Final consolidation", "W1: DP\nW2: DP + bits\nW3: tries; full revision of weak patterns\nW4: full mocks; post-April plan",
     "Full revision of CS core", "35 (cum ~170) + re-solves", "Full syllabus revision; check IBPS/NIC/C-DAC eligibility timing", "4 full-length + 4 mock interviews", "25 targeted + offer negotiation", "Freeze; demo video", "170 problems; offer(s) or strong pipeline; post-April plan written"],
]
sheet("12_Monthly_Roadmap", "12. Month-by-Month Roadmap (Dec 2026 – Apr 2027)",
      ["Month", "Main objective", "Weekly milestones", "Technical subjects", "DSA target", "Govt exam subjects", "Mock tests", "Job applications",
       "Portfolio milestone", "Measurable outcome", "Status"],
      [m + ["Not started"] for m in monthly],
      [12, 22, 54, 26, 18, 30, 24, 22, 30, 34, 12],
      note="Degree is NOT assumed complete by April 2027. Banking/NIC/C-DAC applications become possible only after your final result — April is for building the post-April plan around that date.",
      tab="2E75B6")

# ---------------------------------------------------------------- 13. Timetable
sheet("13_Timetable", "13. Daily & Weekly Timetable (built around 11 h internship + 7 h sleep)",
      ["Schedule", "Time slot", "Activity", "Duration", "Target"],
      [
          ["A. Internship weekday", "06:15–06:45", "Wake, fresh up", "30 m", "—"],
          ["A. Internship weekday", "06:45–07:30", "DSA (fresh mind)", "45 m", "1 problem (or revise 1)"],
          ["A. Internship weekday", "Commute", "Audio/mobile: CS theory flashcards or 10 aptitude questions", "20–30 m", "1 CS concept / 10 Qs"],
          ["A. Internship weekday", "~08:00–19:00", "Internship + travel (11 h)", "—", "—"],
          ["A. Internship weekday", "19:30–20:30", "Dinner, rest, family", "60 m", "—"],
          ["A. Internship weekday", "20:30–21:15", "College work OR technical skill / project (alternate days)", "45 m", "1 small commit or college task"],
          ["A. Internship weekday", "21:15–21:30", "Job applications (Tue/Thu) / tracker update", "15 m", "1 tailored application"],
          ["A. Internship weekday", "22:30–05:30... adjust", "Sleep 7 h (e.g., 23:00–06:00 / 23:15–06:15)", "7 h", "Non-negotiable"],
          ["B. Weekend / holiday", "08:00–10:00", "DSA block (new topic + 2–3 problems)", "2 h", "3 problems"],
          ["B. Weekend / holiday", "10:30–12:00", "Flagship project / skill upgrade", "1.5 h", "1 feature"],
          ["B. Weekend / holiday", "14:00–15:00", "Govt common syllabus (DBMS/OS/CN) + 20 MCQs", "1 h", "1 subtopic"],
          ["B. Weekend / holiday", "15:00–16:00", "Aptitude (Sat) / mock test (Sun)", "1 h", "1 sectional/mock"],
          ["B. Weekend / holiday", "17:00–18:00", "College studies", "1 h", "—"],
          ["B. Weekend / holiday", "Sun 18:00–18:45", "Weekly review + applications batch + plan next week", "45 m", "5 applications, dashboard filled"],
          ["C. Exhausted day", "Any 20–30 min", "Re-solve 1 old problem OR read 1 CS concept OR 10 aptitude Qs", "20–30 m", "Keep the streak; sleep early"],
      ],
      [24, 22, 60, 12, 30],
      note="DAILY TARGETS → Minimum day (exhausted): 30 min, 1 re-solve or 1 concept. Normal weekday: 1–1.5 h, 1 DSA + 1 concept. High-productivity weekday: 2 h, 2 DSA + 1 concept + 1 application. "
           "Weekend normal: 4 h; high: 6 h. Weekly floor: 6 DSA problems, 3 CS subtopics, 1 aptitude set, 5 applications, 1 project feature. Exam periods: drop to minimum-day targets — that is planned, not failure.",
      tab="2E75B6")

# ---------------------------------------------------------------- 14. Daily Habit tracker
start = date(2026, 12, 1)
days = []
d = start
while d <= date(2027, 4, 30):
    days.append(d)
    d += timedelta(days=1)
ws, hr = sheet("14_Daily_Habit", "14. Daily Habit Tracker (1 Dec 2026 – 30 Apr 2027)",
               ["Date", "Day", "Day type (A/B/C)", "Study minutes", "DSA solved", "CS topic done (Y/N)", "Govt/aptitude (Y/N)",
                "Applications sent", "Project work (Y/N)", "Slept 7h (Y/N)", "Target met (auto)", "Notes"],
               [[x, x.strftime("%a"), "B" if x.weekday() >= 5 else "A", None, None, None, None, None, None, None, None, None] for x in days],
               [12, 7, 14, 12, 11, 14, 14, 13, 13, 12, 14, 30], tab="00B050")
for i in range(len(days)):
    r = hr + 1 + i
    ws.cell(row=r, column=1).number_format = "DD-MMM-YY"
    ws.cell(row=r, column=11, value=f'=IF(D{r}="","",IF(OR(AND(C{r}="C",D{r}>=20),AND(C{r}="A",D{r}>=60),AND(C{r}="B",D{r}>=240)),"YES","NO"))')
dv_t = DataValidation(type="list", formula1='"A,B,C"', allow_blank=True)
dv_yn = DataValidation(type="list", formula1='"Y,N"', allow_blank=True)
ws.add_data_validation(dv_t)
ws.add_data_validation(dv_yn)
last = hr + len(days)
dv_t.add(f"C{hr+1}:C{last}")
for col in "FGIJ":
    dv_yn.add(f"{col}{hr+1}:{col}{last}")
ws.conditional_formatting.add(f"K{hr+1}:K{last}", CellIsRule(operator="equal", formula=['"YES"'], fill=PatternFill("solid", fgColor="C6EFCE")))
ws.conditional_formatting.add(f"K{hr+1}:K{last}", CellIsRule(operator="equal", formula=['"NO"'], fill=PatternFill("solid", fgColor="FFC7CE")))
ws.conditional_formatting.add(f"D{hr+1}:D{last}", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=360, color="5B9BD5"))
HABIT_HR = hr
HABIT_LAST = last

# ---------------------------------------------------------------- 15. DSA tracker
ws, hr = sheet("15_DSA_Tracker", "15. DSA Problem Tracker",
               ["#", "Date", "Topic", "Problem name", "Link", "Difficulty", "Pattern", "Time taken (min)", "Solved without help (Y/N)",
                "Revise on (+3d)", "Revise on (+7d)", "Revise on (+21d)", "Confidence (1-5)", "Notes"],
               [[i + 1] + [None] * 13 for i in range(200)],
               [5, 12, 18, 32, 36, 11, 18, 12, 14, 13, 13, 13, 12, 30], tab="ED7D31")
DSA_HR = hr
for i in range(200):
    r = hr + 1 + i
    ws.cell(row=r, column=2).number_format = "DD-MMM-YY"
    for col, n in (("J", 3), ("K", 7), ("L", 21)):
        c = ws[f"{col}{r}"]
        c.value = f'=IF(B{r}="","",B{r}+{n})'
        c.number_format = "DD-MMM-YY"
dvd = DataValidation(type="list", formula1='"Easy,Medium,Hard"', allow_blank=True)
dvtopic = DataValidation(type="list", formula1="='09_DSA_Roadmap'!$B$5:$B$23", allow_blank=True)
ws.add_data_validation(dvd)
ws.add_data_validation(dvtopic)
dvd.add(f"F{hr+1}:F{hr+200}")
dvtopic.add(f"C{hr+1}:C{hr+200}")

# ---------------------------------------------------------------- 16. Tech skills tracker
tech = [
    ("C++ & STL", "DSA"), ("OOP", "Core CS"), ("DBMS theory", "Core CS"), ("SQL (LeetCode SQL 50)", "Core CS"), ("Operating Systems", "Core CS"),
    ("Computer Networks", "Core CS"), ("Software Engineering", "Core CS"), ("Information Security", "Core CS"),
    ("JavaScript deep (event loop, closures)", "Web"), ("TypeScript advanced", "Web"), ("React internals", "Web"), ("Next.js App Router/caching", "Web"),
    ("Node.js internals", "Backend"), ("REST/Auth/OAuth2", "Backend"), ("PostgreSQL indexing & EXPLAIN", "Upgrade #2"), ("Redis caching + BullMQ", "Upgrade"),
    ("System design fundamentals", "Upgrade #1"), ("Docker & Compose", "Upgrade #3"), ("GitHub Actions CI/CD", "Upgrade #3"), ("AWS basics (EC2, S3, IAM, RDS)", "Upgrade #3"),
    ("Testing (Vitest + Playwright)", "Upgrade"), ("RAG evaluation & vector DB", "AI USP"),
]
ws, hr = sheet("16_Tech_Skills", "16. Technical Skills Tracker",
               ["Skill", "Category", "Target month", "Status", "% complete", "Proof (repo/notes link)", "Interview-ready (Y/N)", "Notes"],
               [[s, c, None, "Not started", 0, None, "N", None] for s, c in tech],
               [38, 14, 13, 14, 12, 40, 16, 30], tab="548235")
dvs = DataValidation(type="list", formula1='"Not started,In progress,Done,Revising"', allow_blank=True)
ws.add_data_validation(dvs)
dvs.add(f"D{hr+1}:D{hr+len(tech)}")
for i in range(len(tech)):
    ws.cell(row=hr + 1 + i, column=5).number_format = "0%"
ws.conditional_formatting.add(f"E{hr+1}:E{hr+len(tech)}", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=1, color="70AD47"))
TECH_HR, TECH_N = hr, len(tech)

# ---------------------------------------------------------------- 17. Govt exam tracker
gt = [
    ["AFCAT 01/2027", "Indian Air Force", "Ground Duty Technical", "https://afcat.cdac.in/", "NOT ANNOUNCED (historically notified ~Nov–Dec)", "Not announced", "Not announced", "Historically Feb", "CONDITIONAL", "Final-year allowed (hist.)", "AFCAT + EKT", "P1", "Hard", "10th/12th marksheets, semester marksheets, photo/signature, ID", "Check site this week"],
    ["Indian Army TGC (next course)", "Indian Army", "Technical officer (PC)", "https://joinindianarmy.nic.in/", "NOT ANNOUNCED (hist. Apr & Oct notifications)", "Not announced", "Not announced", "SSB dates after shortlisting", "LIKELY", "Degree by training start", "SSB", "P1", "Hard", "Marksheets, college certificate, ID", "Check monthly"],
    ["Indian Army SSC (Tech) Men", "Indian Army", "Technical officer (SSC)", "https://joinindianarmy.nic.in/", "NOT ANNOUNCED (hist. Jan & Jul)", "Not announced", "Not announced", "—", "LIKELY", "Degree by training start", "SSB", "P1", "Hard", "Same", "Check monthly"],
    ["Navy SSC IT (Executive)", "Indian Navy", "IT officer", "https://www.joinindiannavy.gov.in/", "NOT ANNOUNCED", "Not announced", "Not announced", "—", "CONDITIONAL", "Verify", "SSB", "P2", "Hard", "Marksheets, CGPA→% certificate", "Get CGPA conversion cert"],
    ["GATE 2027 (CS)", "IIT (organiser for 2027 – verify)", "Gateway exam", "https://gate2027.iitg.ac.in/", "Registration window likely CLOSED – VERIFY", "~Aug 2026 (hist.)", "~Oct 2026 (hist.)", "Feb 2027 (hist. pattern)", "ELIGIBLE", "Final-year allowed", "GATE CS", "P2", "Hard", "Photo, sign, ID, category cert", "Verify if registered; else plan GATE 2028"],
    ["IBPS SO (CRP SPL) – 2027 cycle", "IBPS", "IT Officer Scale I", "https://www.ibps.in/", "NOT ANNOUNCED (hist. Jul–Aug)", "Not announced", "Not announced", "Hist. Prelims Nov–Dec", "NOT ELIGIBLE (yet)", "Degree by reg. close", "See 04_Banking_IT", "P1", "Moderate", "Degree/provisional cert, ID, photo, sign, thumb, handwritten declaration", "Track final result date"],
    ["SBI SCO – IT posts", "SBI", "Asst Manager Systems etc.", "https://sbi.co.in/web/careers", "Irregular", "—", "—", "—", "NOT ELIGIBLE (yet)", "Graduates", "Post-wise", "P2", "Moderate", "Degree, experience certs", "Check monthly"],
    ["NIC Scientist B / STA-A", "NIC via NIELIT", "Central govt IT", "https://www.nic.gov.in/", "NOT ANNOUNCED (last: 2023)", "—", "—", "—", "NOT ELIGIBLE (yet)", "Graduates", "CS + aptitude", "P1", "Hard", "Degree, ID", "Check monthly"],
    ["C-DAC Project Engineer", "C-DAC", "Contract engineer", "https://careers.cdac.in/", "Rolling (centre-wise)", "Varies", "Varies", "—", "NOT ELIGIBLE (yet)", "Graduates (some 'result awaited')", "CS core", "P1", "Moderate", "Degree, marksheets", "Watch Mumbai/Pune centres"],
    ["BEL PE / Trainee Engineer", "BEL", "Engineer", "https://bel-india.in/job-notifications/", "Irregular", "—", "—", "—", "NOT ELIGIBLE (yet)", "Graduates", "CS + aptitude", "P2", "Moderate–Hard", "Degree", "Check monthly"],
    ["ECIL GET / Technical Officer", "ECIL", "Engineer", "https://www.ecil.co.in/jobs.html", "Irregular", "—", "—", "—", "NOT ELIGIBLE (yet)", "Graduates", "CS", "P2", "Moderate", "Degree", "Check monthly"],
    ["DRDO Scientist B (RAC)", "DRDO", "Scientist", "https://rac.gov.in/", "Irregular", "—", "—", "—", "NOT ELIGIBLE (yet)", "Graduate + GATE", "GATE CS", "P2", "Very Hard", "GATE scorecard, degree", "After GATE"],
    ["ISRO Scientist SC (CS)", "ISRO ICRB", "Scientist", "https://www.isro.gov.in/Careers.html", "Irregular", "—", "—", "—", "CONDITIONAL", "Verify", "CS core", "P2", "Very Hard", "Marksheets", "Check monthly"],
    ["NABARD Grade A (IT)", "NABARD", "Asst Manager IT", "https://www.nabard.org/", "IT stream not every cycle", "—", "—", "—", "NOT ELIGIBLE (yet)", "Graduates", "See 04", "P3", "Hard", "Degree", "Low priority"],
]
ws, hr = sheet("17_Govt_Exam_Tracker", "17. Government Exam Notification & Application Tracker",
               ["Exam", "Organisation", "Job role", "Official URL", "Notification status", "Application start", "Last date", "Exam date",
                "My eligibility", "Graduation cutoff rule", "Syllabus", "Priority", "Difficulty", "Required documents", "Next action", "Applied (Y/N)", "Date verified"],
               [g + ["N", None] for g in gt],
               [28, 18, 22, 34, 34, 16, 14, 18, 18, 24, 18, 10, 12, 36, 28, 11, 13],
               note="All dates here are HISTORICAL PATTERNS or NOT ANNOUNCED. Replace with CONFIRMED dates only from the official notification, and fill 'Date verified'.",
               tab="C00000")
GOV_HR, GOV_N = hr, len(gt)

# ---------------------------------------------------------------- 18. Job tracker
ws, hr = sheet("18_Job_Tracker", "18. Job Application Tracker",
               ["#", "Date applied", "Company", "Role", "Source", "Job link", "Location/Mode", "Referral? (Y/N)", "Resume version",
                "Status", "Contact / recruiter", "Follow-up date (auto +7d)", "OA date", "Interview date", "Outcome", "Notes"],
               [[i + 1] + [None] * 15 for i in range(150)],
               [5, 12, 22, 24, 14, 32, 16, 12, 12, 16, 22, 16, 12, 13, 14, 30], tab="548235")
JOB_HR = hr
dvst = DataValidation(type="list", formula1='"Applied,OA,Interview,Offer,Rejected,Ghosted,Withdrawn"', allow_blank=True)
dvsrc = DataValidation(type="list", formula1='"LinkedIn,Naukri,Wellfound,Instahyre,Cutshort,Careers page,Referral,Cold email,Campus,Other"', allow_blank=True)
ws.add_data_validation(dvst)
ws.add_data_validation(dvsrc)
dvst.add(f"J{hr+1}:J{hr+150}")
dvsrc.add(f"E{hr+1}:E{hr+150}")
for i in range(150):
    r = hr + 1 + i
    ws.cell(row=r, column=2).number_format = "DD-MMM-YY"
    c = ws.cell(row=r, column=12, value=f'=IF(B{r}="","",B{r}+7)')
    c.number_format = "DD-MMM-YY"
for val, col in (("Offer", "C6EFCE"), ("Interview", "BDD7EE"), ("OA", "FFEB9C"), ("Rejected", "FFC7CE")):
    ws.conditional_formatting.add(f"J{hr+1}:J{hr+150}", CellIsRule(operator="equal", formula=[f'"{val}"'], fill=PatternFill("solid", fgColor=col)))

# ---------------------------------------------------------------- 19. Job strategy
sheet("19_Job_Strategy", "19. Job Application Strategy (quality > quantity)",
      ["Component", "What to do", "Weekly target / detail"],
      [
          ["Volume", "5–8 tailored applications/week (Dec 3–5). Never mass-apply with one resume.", "~120 total by April"],
          ["Mix", "50% startups (Wellfound/Instahyre/Cutshort), 30% product/fintech (careers pages), 20% service-co. backup (TCS NQT, Infosys SP, Accenture)", "Weekly"],
          ["Finding genuine fresher roles", "Filter LinkedIn by 'Entry level' + 'Past week'; company careers pages; YC Work at a Startup; Naukri 0–1 yrs; avoid any posting asking for fees", "Daily 10-min scan"],
          ["Resume", "1 page, ATS-friendly; 3 variants: Full-stack, Backend/Python, AI-app. Quantify: '2,000+ registrations, ~1,000 MAU' for UIForge.", "Keep versions in tracker"],
          ["LinkedIn", "Headline: 'Full-Stack & AI Developer | Next.js · Node · FastAPI · PostgreSQL | Founder, UIForge'. Post 1 build-log/week about HireTrack.", "1 post + 10 connections/week"],
          ["Referrals", "Find alumni at target companies (LinkedIn → college filter). Short message with job ID + resume + 2-line fit.", "3 referral asks/week"],
          ["Cold email", "To founders/eng leads at startups: subject 'Full-stack dev (Next.js/FastAPI) – built UIForge (2k users)'; 4–5 lines; 1 link to live project.", "3–5/week"],
          ["Recruiters/HR", "Polite, specific, attach role ID; never spam; follow up once after 7 days.", "—"],
          ["Follow-up", "Tracker auto-computes +7 day follow-up; one follow-up only, then mark Ghosted after 21 days.", "Sunday review"],
          ["Interview tracking", "Log every OA/interview; after each, write 3 questions asked + what to improve in Notes.", "—"],
          ["Platforms", "LinkedIn Jobs, Naukri, Wellfound, Instahyre, Cutshort, Hirist, company careers pages, YC Work at a Startup, Unstop (hiring challenges)", "—"],
          ["Using ApplyFlow / HireTrack", "Import this Job Tracker as CSV into your Postgres DB; use Gmail OAuth to send personalised, rate-limited emails; auto-set follow-up reminders; RAG to match resume to JD. Keep sends manual-approved to avoid spam.", "Turns your job hunt into a portfolio demo"],
          ["GitHub", "Pin 4 repos (HireTrack, LexNova, UIForge-related, AUV-crypto). Each with README: problem, architecture diagram, stack, setup, screenshots, tests, live link.", "By end Jan"],
          ["Portfolio site", "Single Next.js page: about, 4 projects with metrics, resume download, contact.", "By end Dec"],
      ],
      [26, 100, 30], tab="548235")

# ---------------------------------------------------------------- 20. Weekly dashboard
weeks = []
ws_ = date(2026, 11, 30)  # Monday
for i in range(22):
    weeks.append(ws_ + timedelta(days=7 * i))
H, L = HABIT_HR + 1, HABIT_LAST
J1, J2 = JOB_HR + 1, JOB_HR + 150
D1, D2 = DSA_HR + 1, DSA_HR + 200
rows = []
for i, w in enumerate(weeks):
    r = None  # placeholder
    rows.append([f"W{i+1}", w, w + timedelta(days=6)] + [None] * 9)
ws, hr = sheet("20_Weekly_Dashboard", "20. Weekly Performance Dashboard (auto-filled from trackers)",
               ["Week", "Start", "End", "Study hours", "DSA solved", "DSA target", "CS topic days", "Applications", "App target",
                "Days target met", "Score %", "Reflection / fix for next week"],
               rows, [7, 12, 12, 12, 11, 11, 13, 13, 11, 14, 10, 50], tab="00B050")
for i in range(len(weeks)):
    r = hr + 1 + i
    for col in "BC":
        ws[f"{col}{r}"].number_format = "DD-MMM-YY"
    rng = f"'14_Daily_Habit'!$A${H}:$A${L},\">=\"&B{r},'14_Daily_Habit'!$A${H}:$A${L},\"<=\"&C{r}"
    ws[f"D{r}"] = f"=ROUND(SUMIFS('14_Daily_Habit'!$D${H}:$D${L},{rng})/60,1)"
    ws[f"E{r}"] = f"=SUMIFS('14_Daily_Habit'!$E${H}:$E${L},{rng})"
    ws[f"F{r}"] = 6 if i < 4 else 8
    ws[f"G{r}"] = f"=COUNTIFS('14_Daily_Habit'!$F${H}:$F${L},\"Y\",{rng})"
    ws[f"H{r}"] = f"=SUMIFS('14_Daily_Habit'!$H${H}:$H${L},{rng})"
    ws[f"I{r}"] = 4 if i < 5 else 7
    ws[f"J{r}"] = f"=COUNTIFS('14_Daily_Habit'!$K${H}:$K${L},\"YES\",{rng})"
    ws[f"K{r}"] = f"=IFERROR(ROUND(100*(MIN(1,E{r}/F{r})+MIN(1,H{r}/I{r})+J{r}/7)/3,0),0)"
ws.conditional_formatting.add(f"K{hr+1}:K{hr+22}", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=100, color="70AD47"))

# ---------------------------------------------------------------- 21. Mock tests
ws, hr = sheet("21_Mock_Tests", "21. Mock Test & Mock Interview Log",
               ["Date", "Type", "Platform / Interviewer", "Sections", "Score", "Max", "%", "Accuracy %", "Weak areas", "Action"],
               [[None] * 10 for _ in range(60)], [12, 22, 24, 26, 9, 9, 9, 12, 36, 36], tab="7030A0")
MOCK_HR = hr
dvm = DataValidation(type="list", formula1='"Aptitude sectional,Aptitude full,CS MCQ,Coding OA,Mock interview (tech),Mock interview (HR),AFCAT mock"', allow_blank=True)
ws.add_data_validation(dvm)
dvm.add(f"B{hr+1}:B{hr+60}")
for i in range(60):
    r = hr + 1 + i
    ws[f"A{r}"].number_format = "DD-MMM-YY"
    ws[f"G{r}"] = f'=IF(OR(E{r}="",F{r}=""),"",ROUND(100*E{r}/F{r},1))'

# ---------------------------------------------------------------- 22. Resources
sheet("22_Resources", "22. Recommended Learning Resources (deliberately minimal)",
      ["Area", "Resource", "Link", "Use for"],
      [
          ["DSA list", "Striver A2Z DSA Sheet (takeUforward)", "https://takeuforward.org/strivers-a2z-dsa-course/strivers-a2z-dsa-course-sheet-2/", "Topic-wise learning"],
          ["DSA list", "NeetCode 150", "https://neetcode.io/practice", "Interview pattern coverage"],
          ["DSA practice", "LeetCode", "https://leetcode.com/", "Practice + contests (optional)"],
          ["SQL", "LeetCode SQL 50", "https://leetcode.com/studyplan/top-sql-50/", "SQL interview + DBMS"],
          ["C++", "LearnCpp", "https://www.learncpp.com/", "C++ fundamentals"],
          ["CS core", "GeeksforGeeks – OS/DBMS/CN", "https://www.geeksforgeeks.org/", "Interview notes + MCQs"],
          ["CS core (video)", "Gate Smashers (YouTube)", "https://www.youtube.com/@GateSmashers", "OS/DBMS/CN quick theory"],
          ["CS core (deep)", "NPTEL", "https://nptel.ac.in/", "GATE-level depth (later)"],
          ["System design", "System Design Primer", "https://github.com/donnemartin/system-design-primer", "Fresher system design"],
          ["JS", "javascript.info", "https://javascript.info/", "JS deep dive"],
          ["TypeScript", "TypeScript Handbook", "https://www.typescriptlang.org/docs/handbook/intro.html", "Advanced types"],
          ["Next.js", "Next.js Docs", "https://nextjs.org/docs", "App Router, caching"],
          ["Docker", "Docker Docs – Get started", "https://docs.docker.com/get-started/", "Containers"],
          ["AWS", "AWS Skill Builder (Cloud Practitioner Essentials)", "https://skillbuilder.aws/", "AWS basics"],
          ["Security", "OWASP Top 10", "https://owasp.org/www-project-top-ten/", "Web security"],
          ["Aptitude", "IndiaBix", "https://www.indiabix.com/", "Aptitude + reasoning practice"],
          ["Banking mocks", "Oliveboard / Adda247 (free mocks)", "https://www.oliveboard.in/", "IBPS SO pattern mocks"],
          ["Mock interviews", "Pramp / interviewing.io", "https://www.pramp.com/", "Peer mock interviews"],
          ["Defence", "Official AFCAT portal (syllabus & pattern)", "https://afcat.cdac.in/", "AFCAT/EKT pattern"],
      ],
      [18, 44, 70, 32], tab="808080")

# ---------------------------------------------------------------- 23. Final strategy
ws = wb.create_sheet("23_Final_Strategy")
ws.sheet_properties.tabColor = "1F3864"
ws["A1"] = "23. Final Career Strategy & Next Steps"
ws["A1"].font = TITLE_FONT
blocks = [
    ("Is 'private first, govt in parallel' right?", [
        "YES — with one adjustment: govt prep in Dec–Apr should be ONLY the common CS foundation + aptitude, because (a) it doubles as interview prep and "
        "(b) you are NOT yet eligible for most civilian/banking posts until your degree result is declared. The only govt routes open to you now are "
        "uniformed officer entries (Army TGC/SSC Tech, AFCAT, possibly Navy SSC IT) and GATE."]),
    ("Career tracks", [
        "PRIMARY: Full-stack / Backend / AI-application developer at a product startup or fintech (Mumbai/Pune/Bengaluru/remote).",
        "SECONDARY: Government civilian IT after graduation — IBPS SO IT (2027 cycle), NIC Scientist-B/STA-A, C-DAC Project Engineer.",
        "BACKUP: Service-company higher bands (TCS Digital/Prime, Infosys SP/DSE) + defence officer entries (TGC/AFCAT) if you want a uniformed career.",
        "COMMON SKILLS: DSA, DBMS/SQL, OS, CN, OOP, aptitude, communication.",
        "TRACK-SPECIFIC: Private → system design, projects, Docker/AWS. Banking → banking awareness, data warehousing. GATE/DRDO → maths, TOC, compilers. Defence → SSB, fitness, GA."]),
    ("Career comparison (1=low, 5=high; subjective guidance)", []),
]
r = 3
for title, items in blocks:
    ws.cell(row=r, column=1, value=title).font = Font(bold=True, size=12, color="1F3864")
    r += 1
    for it in items:
        ws.cell(row=r, column=1, value="• " + it).alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=8)
        ws.row_dimensions[r].height = 48
        r += 1
    r += 1
r -= 1
cmp_h = ["Path", "Salary (early)", "Salary (long-term)", "Stability", "Growth", "Work nature", "Selection difficulty", "Your eligibility now"]
cmp_rows = [
    ["Private software dev", "4–5", "5", "2–3", "5", "Building products, fast learning", "Medium", "ELIGIBLE"],
    ["Banking IT Officer (IBPS/SBI)", "3", "3", "5", "3", "IT ops/support, some dev, transfers", "Medium", "After graduation"],
    ["Defence technical officer", "3–4", "4", "5", "4", "Leadership + tech, postings anywhere, discipline", "High (SSB)", "LIKELY"],
    ["DRDO / ISRO scientist", "3–4", "4", "5", "4", "R&D", "Very high (GATE)", "After GATE"],
    ["Govt civilian IT (NIC)", "3–4", "4", "5", "3–4", "E-governance systems", "High", "After graduation"],
    ["PSU technical (BEL/ECIL/C-DAC)", "3", "3–4", "4 (contract lower)", "3", "Defence electronics / R&D projects", "Medium", "After graduation"],
]
for c, h in enumerate(cmp_h, 1):
    cell = ws.cell(row=r, column=c, value=h)
    cell.fill, cell.font, cell.border = HDR_FILL, HDR_FONT, BORDER
for row in cmp_rows:
    r += 1
    for c, v in enumerate(row, 1):
        cell = ws.cell(row=r, column=c, value=v)
        cell.border, cell.alignment = BORDER, WRAP
r += 2
for title, items in [
    ("TOP 5 realistic government targets (in order)", [
        "1. IBPS SO – IT Officer (2027 cycle) — best syllabus overlap, moderate difficulty; eligibility depends on your result date.",
        "2. NIC Scientist-B / STA-A — pure IT, central govt; same CS foundation.",
        "3. C-DAC Project Engineer — fastest to get after graduation; Mumbai centres; R&D exposure (contract).",
        "4. Indian Army TGC / SSC Tech — OPEN to you now as a final-year student (if you want a uniformed career).",
        "5. AFCAT Ground Duty Technical — open now; CGPA→% must meet threshold."]),
    ("IGNORE for now", [
        "RBI Grade B / RBI Assistant (no IT pathway), DRDO CEPTAM STA-B (qualification mismatch), Navy civilian tradesman (below qualification), "
        "NABARD/SIDBI (IT stream irregular), CERT-In/NCIIPC (need experience), DRDO Scientist B until you have a GATE score."]),
    ("Immediately after April 2027", [
        "1. If you have an offer: join, negotiate start date after exams; keep 3–4 h/week for IBPS SO prep if you still want a govt option.",
        "2. If not: keep 8 applications/week, and add C-DAC/BEL/ECIL contract posts the day your result is out.",
        "3. Watch IBPS SO notification (hist. Jul–Aug) — begin Professional Knowledge + Mains-specific topics in May.",
        "4. Decide on GATE 2028 (apply ~Aug–Sep 2027) only if DRDO/ISRO/M.Tech genuinely interests you.",
        "5. Get provisional degree certificate + CGPA-to-% conversion certificate ready — many forms need them."]),
]:
    ws.cell(row=r, column=1, value=title).font = Font(bold=True, size=12, color="1F3864")
    r += 1
    for it in items:
        ws.cell(row=r, column=1, value=it).alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=8)
        ws.row_dimensions[r].height = 36
        r += 1
    r += 1
for c, w in enumerate([32, 14, 16, 16, 10, 40, 18, 18], 1):
    ws.column_dimensions[get_column_letter(c)].width = w

# ---------------------------------------------------------------- 24. Career dashboard
ws = wb.create_sheet("24_Career_Dashboard", 1)
ws.sheet_properties.tabColor = "FF0000"
ws["A1"] = "PERSONAL CAREER DASHBOARD (auto-calculated)"
ws["A1"].font = Font(bold=True, size=18, color="1F3864")
kpis = [
    ("Days logged", f"=COUNT('14_Daily_Habit'!D{H}:D{L})", "151 days in plan"),
    ("Daily study completion (days target met)", f"=COUNTIF('14_Daily_Habit'!K{H}:K{L},\"YES\")", "Aim ≥ 80% of logged days"),
    ("Completion rate", "=IFERROR(B4/B3,0)", ""),
    ("Total study hours", f"=ROUND(SUM('14_Daily_Habit'!D{H}:D{L})/60,1)", "Target ≈ 330 h"),
    ("DSA problems solved", f"=COUNTA('15_DSA_Tracker'!D{D1}:D{D2})", "Target 170"),
    ("DSA progress", "=B7/170", ""),
    ("Technical topics completed", f"=COUNTIF('16_Tech_Skills'!D{TECH_HR+1}:D{TECH_HR+TECH_N},\"Done\")", f"of {TECH_N}"),
    ("Govt foundation syllabus completed (CS days logged)", f"=COUNTIF('14_Daily_Habit'!G{H}:G{L},\"Y\")", "Study-days on govt/aptitude"),
    ("Mock tests taken", f"=COUNT('21_Mock_Tests'!E{MOCK_HR+1}:E{MOCK_HR+60})", "Target ≥ 20"),
    ("Average mock score %", f"=IFERROR(AVERAGE('21_Mock_Tests'!G{MOCK_HR+1}:G{MOCK_HR+60}),0)", ""),
    ("Job applications sent", f"=COUNTA('18_Job_Tracker'!C{J1}:C{J2})", "Target ≈ 120"),
    ("OAs received", f"=COUNTIF('18_Job_Tracker'!J{J1}:J{J2},\"OA\")", ""),
    ("Interviews attended", f"=COUNTIF('18_Job_Tracker'!J{J1}:J{J2},\"Interview\")+COUNTIF('18_Job_Tracker'!J{J1}:J{J2},\"Offer\")", ""),
    ("Offers", f"=COUNTIF('18_Job_Tracker'!J{J1}:J{J2},\"Offer\")", "Goal ≥ 1"),
    ("Govt exams applied", f"=COUNTIF('17_Govt_Exam_Tracker'!P{GOV_HR+1}:P{GOV_HR+GOV_N},\"Y\")", ""),
    ("Portfolio progress (HireTrack %)", 0, "Update manually: 0–100%"),
]
for c, h in enumerate(["Metric", "Value", "Target / note"], 1):
    cell = ws.cell(row=2, column=c, value=h)
    cell.fill, cell.font = HDR_FILL, HDR_FONT
for i, (k, v, n) in enumerate(kpis, start=3):
    ws.cell(row=i, column=1, value=k).font = Font(bold=True)
    vc = ws.cell(row=i, column=2, value=v)
    vc.font = Font(bold=True, size=13, color="1F3864")
    vc.alignment = Alignment(horizontal="center")
    ws.cell(row=i, column=3, value=n).font = NOTE_FONT
    for c in range(1, 4):
        ws.cell(row=i, column=c).border = BORDER
for ref in ("B5", "B8", "B18"):
    ws[ref].number_format = "0%"
ws["B12"].number_format = "0.0"
ws.conditional_formatting.add("B8", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=1, color="ED7D31"))

r = len(kpis) + 5
ws.cell(row=r, column=1, value="MONTHLY REVIEW").font = Font(bold=True, size=13, color="1F3864")
r += 1
mh = ["Month", "Study hrs", "DSA solved", "Applications", "What worked", "What didn't", "Change next month", "Self-rating (1-10)"]
for c, h in enumerate(mh, 1):
    cell = ws.cell(row=r, column=c, value=h)
    cell.fill, cell.font = HDR_FILL, HDR_FONT
months = [(date(2026, 12, 1), date(2026, 12, 31)), (date(2027, 1, 1), date(2027, 1, 31)), (date(2027, 2, 1), date(2027, 2, 28)),
          (date(2027, 3, 1), date(2027, 3, 31)), (date(2027, 4, 1), date(2027, 4, 30))]
for s, e in months:
    r += 1
    ws.cell(row=r, column=1, value=s.strftime("%b %Y"))
    crit = f"'14_Daily_Habit'!$A${H}:$A${L},\">=\"&DATE({s.year},{s.month},1),'14_Daily_Habit'!$A${H}:$A${L},\"<=\"&DATE({e.year},{e.month},{e.day})"
    ws.cell(row=r, column=2, value=f"=ROUND(SUMIFS('14_Daily_Habit'!$D${H}:$D${L},{crit})/60,1)")
    ws.cell(row=r, column=3, value=f"=SUMIFS('14_Daily_Habit'!$E${H}:$E${L},{crit})")
    ws.cell(row=r, column=4, value=f"=SUMIFS('14_Daily_Habit'!$H${H}:$H${L},{crit})")
    for c in range(1, 9):
        ws.cell(row=r, column=c).border = BORDER
        ws.cell(row=r, column=c).alignment = WRAP
for c, w in enumerate([46, 14, 30, 13, 30, 30, 30, 16], 1):
    ws.column_dimensions[get_column_letter(c)].width = w

wb.save(OUT)
print("saved", OUT, [s.title for s in wb.worksheets])
