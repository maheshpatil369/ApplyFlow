"""Interview preparation: question lists built from the job, your resume and stored company research.

Rule-based and offline (no AI API needed). Questions are practice prompts, not claims about what a company
asks: company questions only use facts saved by Company Research (with their source URLs).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Application, Company, InterviewQuestion, ResumeSkill
from app.services.normalize import norm_company
from app.services.skills import extract_skills

DEFAULT_CHECKLIST = (
    "Re-read the job description",
    "Research the company (products, news, values)",
    "Prepare a 60-second 'tell me about yourself'",
    "Review every project on the resume you sent",
    "Practise core technical topics for this role",
    "Prepare 2-3 questions to ask the interviewer",
    "Test camera, mic and link (or plan the route)",
    "Keep a copy of your resume and ID ready",
)

TECH_BANK: dict[str, list[str]] = {
    "python": [
        "What is the difference between a list and a tuple in Python, and when would you use each?",
        "Explain Python decorators and give an example of where you used one.",
        "How does the GIL affect multi-threaded Python programs?",
    ],
    "java": [
        "Explain the difference between an interface and an abstract class in Java.",
        "How does HashMap work internally?",
        "What happens during garbage collection in the JVM?",
    ],
    "javascript": [
        "Explain closures in JavaScript with an example.",
        "What is the event loop, and how do promises and async/await fit into it?",
        "What is the difference between == and ===?",
    ],
    "typescript": ["What problems does TypeScript solve over JavaScript? Explain generics with an example."],
    "react": [
        "How does React decide when to re-render a component?",
        "Explain useEffect's dependency array and common mistakes with it.",
        "How would you manage state shared by many components?",
    ],
    "node.js": ["How does Node.js handle many concurrent requests on a single thread?"],
    "sql": [
        "Explain the different JOIN types with an example.",
        "What is an index, and when can it make a query slower?",
        "Write a query to find the second-highest salary in a table.",
    ],
    "postgresql": ["How do transactions and isolation levels work in PostgreSQL?"],
    "mongodb": ["When would you choose MongoDB over a relational database?"],
    "aws": ["Which AWS services have you used, and how would you design a simple scalable web app on AWS?"],
    "docker": ["What is the difference between an image and a container? How would you shrink a large image?"],
    "kubernetes": ["Explain Pods, Deployments and Services in Kubernetes."],
    "git": ["How do you resolve a merge conflict? What is the difference between merge and rebase?"],
    "linux": ["How would you find which process is using a port, and check disk usage on Linux?"],
    "c++": ["Explain RAII and smart pointers in C++.", "What is the difference between a virtual function and a pure virtual function?"],
    "c": ["Explain pointers vs arrays in C, and what causes a segmentation fault."],
    "machine learning": [
        "Explain the bias-variance trade-off.",
        "How do you handle an imbalanced dataset?",
        "How would you evaluate a classification model beyond accuracy?",
    ],
    "django": ["Explain the request/response cycle in Django and how the ORM avoids N+1 queries."],
    "fastapi": ["How does dependency injection work in FastAPI?"],
    "spring boot": ["How does Spring Boot auto-configuration work?"],
    "rest api": ["What makes an API RESTful? How do you version and secure a REST API?"],
    "data structures": ["Reverse a linked list. What is its time and space complexity?"],
    "algorithms": ["Explain the difference between BFS and DFS and when you would use each."],
    "selenium": ["How do you handle dynamic elements and waits in Selenium?"],
    "testing": ["What is the difference between unit, integration and end-to-end tests?"],
}
FUNDAMENTALS = [
    "Explain time and space complexity with an example from your own code.",
    "What are the four pillars of object-oriented programming?",
    "What happens when you type a URL into a browser and press Enter?",
    "Explain the difference between a process and a thread.",
]
HR_BANK = [
    "Tell me about yourself.",
    "Why do you want this role?",
    "Describe a time you worked in a team and there was a disagreement. What did you do?",
    "What is your biggest strength, and one weakness you are working on?",
    "Where do you see yourself in three years?",
    "Describe a time you failed and what you learned.",
    "Are you comfortable with the location / relocation and the joining timeline?",
]
FRESHER_BANK = [
    "Walk me through your final-year / major project.",
    "Which subject did you enjoy most in college and why?",
    "How do you learn a new technology quickly? Give a recent example.",
    "Have you done any internships? What did you contribute?",
    "Why should we hire you over other freshers?",
]


def job_skills(app: Application) -> list[str]:
    job = app.job
    if job is not None and job.skills:
        return list(job.skills)
    return extract_skills(f"{app.job_title} {(job.description if job else '')}")


def build_questions(db: Session, app: Application) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    skills = job_skills(app)
    for s in skills[:8]:
        bank = TECH_BANK.get(s.lower())
        if bank:
            out += [("technical", q) for q in bank[:2]]
        else:
            out.append(("technical", f"How have you used {s}? Describe a problem you solved with it."))
    out += [("technical", q) for q in FUNDAMENTALS[: 2 if skills else 4]]
    if app.resume_id:
        projects = db.scalars(
            select(ResumeSkill.value).where(ResumeSkill.resume_id == app.resume_id, ResumeSkill.category == "project").limit(3)
        ).all()
        for p in projects:
            out += [
                ("project", f"Walk me through {p}: the problem, your role, the tech stack and the result."),
                ("project", f"What was the hardest technical challenge in {p}, and what would you do differently?"),
            ]
    if not any(c == "project" for c, _ in out):
        out.append(("project", "Pick the project on your resume you are proudest of and explain its architecture."))
    out += [("hr", q) for q in HR_BANK]
    out += [("fresher", q) for q in FRESHER_BANK]
    company = app.company
    out.append(("company", f"Why do you want to work at {company}?"))
    out.append(("company", f"What do you know about {company} and the team you are interviewing for?"))
    research = db.scalar(select(Company).where(Company.norm_name == norm_company(company)))
    if research is not None:
        if research.products:
            out.append(
                ("company", f"{company}'s published products include: {research.products[:200]}. Which interests you most, and why?")
            )
        if research.tech_focus:
            out.append(("company", f"{company} works with {', '.join(research.tech_focus[:5])}. How does your experience relate?"))
    return out


def generate_for(db: Session, app: Application) -> int:
    """Add generated questions that are not already saved for this application. Returns how many were added."""
    have = {q.question for q in db.scalars(select(InterviewQuestion).where(InterviewQuestion.application_id == app.id)).all()}
    added = 0
    for category, question in build_questions(db, app):
        if question not in have:
            db.add(InterviewQuestion(application_id=app.id, category=category, question=question, origin="generated"))
            have.add(question)
            added += 1
    return added
