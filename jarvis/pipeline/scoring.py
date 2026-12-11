import hashlib
import re
from datetime import datetime, time, timedelta

from rapidfuzz import fuzz

from jarvis.pipeline.normalize import normalize_company

ALIASES = {
    "ml": "machine learning",
    "js": "javascript",
    "py": "python",
    "dsa": "data structures and algorithms",
    "c++": "c++",
    "github": "git/github",
    "nodejs": "node.js",
    "reactjs": "react",
    "llm": "llms",
    "sql": "sql",
    "pytorch": "pytorch",
    "docker": "docker",
    "java": "java",
    "go": "go",
    "typescript": "typescript",
    "aws": "aws",
}
CLOSED = re.compile(
    r"no longer accepting|position (?:has been )?filled|applications? (?:are |have )?closed",
    re.IGNORECASE,
)
INJECTION = re.compile(
    r"ignore (?:all |the )?(?:previous|prior) instructions|system prompt|send your resume to",
    re.IGNORECASE,
)


def skills(text, profile):
    owned = {
        s.casefold() for group in profile.skills.model_dump().values() for s in group
    }
    words = {**{s: s for s in owned}, **{s: s for s in ALIASES.values()}, **ALIASES}
    found = {
        name
        for term, name in words.items()
        if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.IGNORECASE)
    }
    return found, {words.get(s, s) for s in owned}


def deadline(value, now):
    if not value:
        return None
    match = re.search(r"\bin (\d+) days?\b", value, re.IGNORECASE)
    if match and len(match[1]) <= 4:
        return datetime.combine(
            now.date() + timedelta(days=int(match[1])), time.max, now.tzinfo
        )
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%d/%m/%Y", "%B %d, %Y"):
        try:
            return datetime.combine(
                datetime.strptime(value.strip(), fmt).date(), time.max, now.tzinfo
            )
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=now.tzinfo)
    except ValueError:
        return None


def norm_city(location):
    return re.split(r"[,|]", (location or "").casefold())[0].strip()


def fingerprint(job):
    return hashlib.sha256(
        "|".join(
            [
                normalize_company(job.company),
                " ".join(job.title.lower().split()),
                norm_city(job.location),
            ]
        ).encode()
    ).hexdigest()


def same_role(job, other):
    if norm_city(job.location) != norm_city(other.location):
        return False
    a = normalize_company(job.company) + " " + job.title.lower()
    b = normalize_company(other.company) + " " + other.title.lower()
    if fuzz.token_set_ratio(a, b) < 92:
        return False
    direct = job.raw.get("job_url_direct")
    if direct and direct == other.canonical_url:
        return True
    return bool(
        job.description
        and other.description
        and fuzz.ratio(
            job.description[:1500].casefold(), other.description[:1500].casefold()
        )
        >= 90
    )


def evaluate(job, profile, cfg, now, watch):
    title = job.title.casefold()
    text = title + " " + job.description.casefold()
    location = (job.location or "").casefold()
    remote = bool(re.search(r"\bremote\b|work from home", location))
    found, owned = skills(text, profile)
    end = deadline(job.deadline_text, now)
    reasons = {}
    if re.search(r"\b(senior|lead|manager|staff)\b", title) or any(
        int(n) >= 3
        for n in re.findall(
            r"\b(\d+)\+?\s*years?(?: of)? (?:professional |work )?experience", text
        )
    ):
        reasons["SENIORITY"] = (
            "Senior title or at least three years of experience required"
        )
    years = re.findall(
        r"(?:class of|graduat(?:ing|ion year)|batch of)\s*[: -]?\s*((?:20\d{2})(?:\s*(?:/|,|or|and|[-–])\s*20\d{2})*)",
        text,
    )
    if profile.education:
        edu = profile.education[0]
        allowed_years = set()
        for group in years:
            numbers = [int(n) for n in re.findall(r"20\d{2}", group)]
            if re.fullmatch(r"20\d{2}\s*[-–]\s*20\d{2}", group):
                allowed_years.update(range(numbers[0], numbers[-1] + 1))
            else:
                allowed_years.update(numbers)
        if (years and edu.graduation_year not in allowed_years) or (
            "final year only" in text and "final" not in edu.stage.lower()
        ):
            reasons["GRAD_YEAR"] = (
                "Posting graduation requirement excludes the configured education stage"
            )
    city = profile.identity.location.split(",")[0].strip().casefold()
    allowed = any(
        x.casefold() in location
        for x in profile.targets.locations
        if x.casefold() != "remote"
    )
    if "india" in {x.casefold() for x in profile.targets.locations}:
        allowed = allowed or bool(
            re.search(
                r"\b(bengaluru|bangalore|mumbai|pune|chennai|gurugram|gurgaon|noida|delhi|kolkata|hyderabad|ahmedabad|kochi)\b",
                location,
            )
        )
    if location and not (allowed or remote and profile.targets.remote_ok):
        reasons["LOCATION"] = f"Outside preferred locations: {job.location}"
    if end and end < now or CLOSED.search(text):
        reasons["EXPIRED"] = "Deadline passed or posting explicitly closed"
    strong = any(r.casefold() in title for r in profile.targets.roles)
    secondary = any(
        r.casefold() in title
        for r in [*profile.targets.secondary_roles, "backend", "full stack", "python"]
    )
    if not strong and not secondary and not found & owned:
        reasons["ROLE_MISMATCH"] = "No target role phrase or matching skill"
    w = cfg.scoring.rule_weights
    age = (now.date() - job.posted_at.date()).days if job.posted_at else None
    breakdown = {
        "role_title": w.role_title * (1 if strong else 0.5 if secondary else 0),
        "skill_overlap": w.skill_overlap
        * min(1, len(found & owned) / max(3, min(6, len(found)))),
        "location": w.location
        * (
            1
            if city in location or remote and profile.targets.remote_ok
            else 8 / 15
            if allowed
            else 0
        ),
        "recency": w.recency
        * (0.3 if age is None else 1 if age <= 3 else 0.5 if age <= 7 else 0),
        "watchlist": w.watchlist * int(watch),
        "stipend_present": w.stipend_present * bool(job.stipend_text),
    }
    return reasons, breakdown, sorted(found), end


def level(score, days, settings):
    levels = settings.levels
    if (
        score >= levels.critical_score
        and days is not None
        and 0 <= days <= settings.critical_deadline_days
    ):
        return "critical"
    if score >= levels.high_score:
        return "high"
    return "medium" if score >= levels.medium_score else "low"


def stipend(value):
    m = re.fullmatch(
        r"\s*(?:₹|INR|Rs\.?)\s*([\d,]+)\s*(?:/|per\s+)month\s*",
        value or "",
        re.IGNORECASE,
    )
    return int(m[1].replace(",", "")) if m else None
