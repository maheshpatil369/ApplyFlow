"""Curated technology vocabulary and deterministic skill / role extraction.

The vocabulary is intentionally explicit: every skill has a canonical display name
and a list of aliases. Matching is case-insensitive with technology-aware word
boundaries so that ``java`` does not match ``javascript`` and ``sql`` does not
match ``mysql``.
"""

from __future__ import annotations

import re
from functools import lru_cache

SKILLS: dict[str, list[str]] = {
    # languages
    "Python": ["python", "python3"],
    "Java": ["java", "core java", "java 8", "java 17"],
    "JavaScript": ["javascript", "js", "es6", "ecmascript"],
    "TypeScript": ["typescript", "ts"],
    "C": ["c programming", "c language", "c/c++"],
    "C++": ["c++", "cpp", "c/c++"],
    "C#": ["c#", "csharp", "c sharp"],
    "Go": ["golang", "go lang", "go programming"],
    "Rust": ["rust", "rustlang"],
    "Kotlin": ["kotlin"],
    "Swift": ["swift"],
    "PHP": ["php"],
    "Ruby": ["ruby"],
    "Scala": ["scala"],
    "Dart": ["dart"],
    "Bash": ["bash", "shell scripting", "shell script"],
    "PowerShell": ["powershell"],
    "SQL": ["sql", "t-sql", "pl/sql", "plsql"],
    "HTML": ["html", "html5"],
    "CSS": ["css", "css3"],
    # web frameworks
    "Django": ["django", "django rest framework", "drf"],
    "Flask": ["flask"],
    "FastAPI": ["fastapi"],
    "Node.js": ["node.js", "nodejs", "node js", "node"],
    "Express": ["express", "express.js", "expressjs"],
    "NestJS": ["nestjs", "nest.js"],
    "React": ["react", "react.js", "reactjs"],
    "Next.js": ["next.js", "nextjs"],
    "Angular": ["angular", "angularjs"],
    "Vue.js": ["vue", "vue.js", "vuejs"],
    "Svelte": ["svelte", "sveltekit"],
    "Redux": ["redux"],
    "Tailwind CSS": ["tailwind", "tailwindcss", "tailwind css"],
    "Bootstrap": ["bootstrap"],
    "jQuery": ["jquery"],
    "Spring Boot": ["spring boot", "springboot", "spring"],
    "Hibernate": ["hibernate"],
    ".NET": [".net", "dotnet", "asp.net", ".net core"],
    "Laravel": ["laravel"],
    "Ruby on Rails": ["rails", "ruby on rails"],
    "GraphQL": ["graphql"],
    "REST APIs": ["rest api", "rest apis", "restful", "rest"],
    "gRPC": ["grpc"],
    "WebSockets": ["websocket", "websockets"],
    # mobile
    "Android": ["android"],
    "iOS": ["ios"],
    "Flutter": ["flutter"],
    "React Native": ["react native"],
    # data
    "PostgreSQL": ["postgresql", "postgres"],
    "MySQL": ["mysql"],
    "SQLite": ["sqlite"],
    "MongoDB": ["mongodb", "mongo"],
    "Redis": ["redis"],
    "Elasticsearch": ["elasticsearch", "elastic search", "opensearch"],
    "Kafka": ["kafka"],
    "RabbitMQ": ["rabbitmq"],
    "Pandas": ["pandas"],
    "NumPy": ["numpy"],
    "Machine Learning": ["machine learning", "ml"],
    "Deep Learning": ["deep learning"],
    "TensorFlow": ["tensorflow"],
    "PyTorch": ["pytorch"],
    "scikit-learn": ["scikit-learn", "sklearn"],
    "Data Analysis": ["data analysis", "data analytics"],
    "Power BI": ["power bi", "powerbi"],
    "Tableau": ["tableau"],
    "Excel": ["excel", "ms excel"],
    "Spark": ["spark", "pyspark", "apache spark"],
    # cloud / devops
    "AWS": ["aws", "amazon web services", "ec2", "s3", "lambda"],
    "Azure": ["azure", "microsoft azure"],
    "GCP": ["gcp", "google cloud", "google cloud platform"],
    "Docker": ["docker", "containers", "containerization"],
    "Kubernetes": ["kubernetes", "k8s"],
    "Terraform": ["terraform"],
    "Ansible": ["ansible"],
    "Jenkins": ["jenkins"],
    "GitHub Actions": ["github actions"],
    "GitLab CI": ["gitlab ci", "gitlab-ci"],
    "CI/CD": ["ci/cd", "ci cd", "continuous integration", "continuous delivery"],
    "Linux": ["linux", "unix", "ubuntu", "kali linux", "kali"],
    "Nginx": ["nginx"],
    "Git": ["git", "github", "gitlab", "bitbucket"],
    "Prometheus": ["prometheus"],
    "Grafana": ["grafana"],
    # testing / QA
    "Selenium": ["selenium", "selenium webdriver"],
    "Cypress": ["cypress"],
    "Playwright": ["playwright"],
    "Pytest": ["pytest"],
    "JUnit": ["junit"],
    "TestNG": ["testng"],
    "Jest": ["jest"],
    "Postman": ["postman"],
    "API Testing": ["api testing"],
    "Manual Testing": ["manual testing"],
    "Automation Testing": ["automation testing", "test automation"],
    "JMeter": ["jmeter"],
    # security
    "Network Security": ["network security"],
    "Penetration Testing": ["penetration testing", "pentesting", "pen testing", "vapt"],
    "OWASP": ["owasp", "owasp top 10"],
    "Burp Suite": ["burp suite", "burpsuite", "burp"],
    "Wireshark": ["wireshark"],
    "Nmap": ["nmap"],
    "Metasploit": ["metasploit"],
    "SIEM": ["siem", "splunk", "qradar"],
    "SOC": ["soc", "security operations"],
    "Vulnerability Assessment": ["vulnerability assessment", "vulnerability management"],
    "Incident Response": ["incident response"],
    "Cryptography": ["cryptography"],
    "IAM": ["iam", "identity and access management"],
    # concepts
    "Data Structures": ["data structures", "dsa", "data structures and algorithms"],
    "Algorithms": ["algorithms"],
    "OOP": ["oop", "oops", "object oriented", "object-oriented programming"],
    "System Design": ["system design"],
    "Microservices": ["microservices", "microservice"],
    "Agile": ["agile", "scrum"],
    "Figma": ["figma"],
    "WordPress": ["wordpress"],
}

# Role categories: canonical role -> title patterns (lowercase regex fragments)
ROLE_PATTERNS: dict[str, list[str]] = {
    "software developer": [
        r"software (?:developer|engineer|development engineer)",
        r"\bsde\b",
        r"\bswe\b",
        r"programmer",
        r"application developer",
        r"graduate engineer trainee",
        r"associate engineer",
        r"engineer trainee",
        r"developer trainee",
        r"software trainee",
    ],
    "python developer": [r"python"],
    "backend developer": [r"back[\s-]?end", r"server[\s-]side", r"api developer"],
    "frontend developer": [r"front[\s-]?end", r"\bui developer", r"react(?:\.js|js)? developer", r"angular developer"],
    "full-stack developer": [r"full[\s-]?stack", r"\bmern\b", r"\bmean\b"],
    "web developer": [r"web developer", r"web engineer", r"php developer", r"wordpress developer"],
    "qa/automation": [
        r"\bqa\b",
        r"quality assurance",
        r"test(?:ing)? engineer",
        r"\bsdet\b",
        r"automation (?:tester|engineer)",
        r"software tester",
        r"\btester\b",
        r"\btesting\b",
    ],
    "devops/cloud": [
        r"devops",
        r"dev ops",
        r"cloud (?:engineer|developer|associate|support)",
        r"site reliability",
        r"\bsre\b",
        r"platform engineer",
        r"infrastructure engineer",
        r"\baws\b",
        r"\bazure\b",
    ],
    "cybersecurity": [
        r"cyber[\s-]?security",
        r"security (?:analyst|engineer|associate|intern)",
        r"\bsoc\b",
        r"penetration tester",
        r"\bvapt\b",
        r"infosec",
        r"information security",
        r"application security",
    ],
    "data / ml": [r"data (?:analyst|engineer|scientist)", r"machine learning", r"\bml engineer", r"\bai engineer"],
    "mobile developer": [r"android", r"\bios\b", r"flutter", r"react native", r"mobile (?:developer|engineer)"],
}

GENERIC_TECH_TITLE = re.compile(
    r"developer|engineer|programmer|software|\bsde\b|\bqa\b|devops|\bit\b|technical|technology|coder|"
    r"security analyst|tester|\bsre\b|cloud",
)

NON_TECH_TITLE = re.compile(
    r"\b(?:sales|marketing|business development|bde|recruiter|talent acquisition|human resources|\bhr\b|"
    r"account(?:ant|s)?|finance|customer (?:support|service|success)|telecaller|tele[\s-]?sales|"
    r"content writer|copywriter|graphic designer|video editor|social media|operations executive|"
    r"admin(?:istrative)? assistant|receptionist|counsel(?:l)?or|teacher|tutor|nurse|driver|"
    r"field executive|delivery|warehouse|legal|lawyer|civil engineer|mechanical engineer|"
    r"electrical engineer|site engineer|chemical engineer|pre[\s-]?sales|presales)\b"
)


def _alias_regex(alias: str) -> str:
    return r"(?<![a-z0-9+#.])" + re.escape(alias) + r"(?![a-z0-9+#])"


@lru_cache(maxsize=1)
def _compiled_skills() -> list[tuple[str, re.Pattern[str]]]:
    out = []
    for canonical, aliases in SKILLS.items():
        pattern = "|".join(_alias_regex(a.lower()) for a in sorted(set(aliases), key=len, reverse=True))
        out.append((canonical, re.compile(pattern)))
    return out


@lru_cache(maxsize=1)
def _compiled_roles() -> dict[str, re.Pattern[str]]:
    return {role: re.compile("|".join(pats)) for role, pats in ROLE_PATTERNS.items()}


def extract_skills(text: str) -> list[str]:
    """Return canonical skills found in text, in vocabulary order."""
    low = (text or "").lower()
    return [canonical for canonical, rx in _compiled_skills() if rx.search(low)]


def count_skills(text: str) -> dict[str, int]:
    low = (text or "").lower()
    counts: dict[str, int] = {}
    for canonical, rx in _compiled_skills():
        n = len(rx.findall(low))
        if n:
            counts[canonical] = n
    return counts


def canonical_skill(name: str) -> str:
    """Map a user-entered skill to the vocabulary's canonical name when possible."""
    low = name.strip().lower()
    for canonical, aliases in SKILLS.items():
        if low == canonical.lower() or low in (a.lower() for a in aliases):
            return canonical
    return name.strip()


def skill_in_text(skill: str, text: str) -> bool:
    low = (text or "").lower()
    canonical = canonical_skill(skill)
    for c, rx in _compiled_skills():
        if c == canonical:
            return bool(rx.search(low))
    return bool(re.search(_alias_regex(skill.lower()), low))


def role_pattern(role: str) -> re.Pattern[str]:
    roles = _compiled_roles()
    key = role.strip().lower()
    if key in roles:
        return roles[key]
    words = [re.escape(w) for w in re.split(r"[\s/]+", key) if w]
    return re.compile(r"\b" + r"\W+".join(words) + r"\b") if words else re.compile(r"(?!x)x")


def match_roles(title: str, roles: list[str] | None = None) -> list[str]:
    """Return which roles (from ``roles`` or all known roles) a job title matches."""
    low = (title or "").lower()
    candidates = roles if roles is not None else list(ROLE_PATTERNS)
    return [r for r in candidates if role_pattern(r).search(low)]


def is_technical_title(title: str) -> bool:
    low = (title or "").lower()
    if NON_TECH_TITLE.search(low) and not match_roles(low):
        return False
    return bool(GENERIC_TECH_TITLE.search(low) or match_roles(low) or extract_skills(low))


def human_join(items: list[str]) -> str:
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]
