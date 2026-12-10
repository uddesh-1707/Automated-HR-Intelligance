import re
from datetime import date
from pathlib import Path

from docx import Document
import pymupdf


EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d ().-]{7,}\d)(?!\w)")
SKILL_TERMS = {
    "python", "java", "javascript", "typescript", "react", "fastapi", "sql", "postgresql",
    "aws", "azure", "docker", "kubernetes", "excel", "project management", "data analysis",
    "communication", "leadership", "machine learning", "c++", "go", "node.js",
}


def _docx_text(document) -> str:
    """Paragraphs, tables (many resume templates are tables) and headers, in document order."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    lines: list[str] = []

    def table_lines(table: Table) -> None:
        for row in table.rows:
            seen = []
            for cell in row.cells:
                value = " ".join(part.text.strip() for part in cell.paragraphs if part.text.strip())
                if value and value not in seen:
                    seen.append(value)
            if seen:
                lines.append("  ".join(seen))

    for section in document.sections:
        lines.extend(paragraph.text for paragraph in section.header.paragraphs if paragraph.text.strip())
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            lines.append(Paragraph(child, document).text)
        elif tag == "tbl":
            table_lines(Table(child, document))
    return "\n".join(lines)


def extract_text(filename: str, content: bytes) -> str:
    extension = Path(filename).suffix.lower()
    try:
        if extension == ".txt":
            text = content.decode("utf-8-sig", errors="strict")
        elif extension == ".pdf":
            with pymupdf.open(stream=content, filetype="pdf") as document:
                if document.needs_pass:
                    raise ValueError("The PDF is password protected.")
                text = "\n".join(page.get_text("text", sort=True) for page in document)
                if not text.strip() and any(page.get_images() for page in document):
                    raise ValueError("The PDF appears to be a scan or image-only file; text could not be extracted (OCR is not enabled).")
        elif extension == ".docx":
            from io import BytesIO

            text = _docx_text(Document(BytesIO(content)))
        else:
            raise ValueError("Unsupported resume format. Upload a PDF, DOCX, or TXT file.")
    except UnicodeDecodeError as exc:  # a ValueError subclass, but its message isn't readable for HR
        raise ValueError("The resume is unreadable or damaged.") from exc
    except ValueError:
        raise
    except Exception as exc:  # damaged PDF/DOCX/TXT (e.g. malformed DOCX XML raises lxml's XMLSyntaxError)
        raise ValueError("The resume is unreadable or damaged.") from exc

    if not text.strip():
        raise ValueError("The resume does not contain readable text.")
    return text[:100_000]


_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                 "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "twenty": 20}
_NUMBER = r"(?<![\d.])(\d{1,2}(?:\.\d{1,2})?|" + "|".join(_NUMBER_WORDS) + r")\b"
_YEARS = r"\s*\+?\s*(?:years?|yrs?)\b\.?"
STATED_EXPERIENCE = [
    # "5 years of experience", "5+ yrs exp", "6 years of hands-on industry experience"
    re.compile(_NUMBER + _YEARS + r"\s+(?:of\s+)?(?:[a-z-]+\s+){0,3}?(?:experience|exp)\b", re.IGNORECASE),
    # "Experience: 5 years", "Total experience - 6 yrs", "experience of over 4 years"
    re.compile(r"\bexperience\s*(?:[:\-\u2013\u2014]|of)?\s*(?:about|over|around|nearly|almost)?\s*" + _NUMBER + _YEARS,
               re.IGNORECASE),
]
_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10,
           "nov": 11, "dec": 12}
_DATE = (r"(?:(?P<{p}mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s*(?P<{p}myear>(?:19|20)\d{{2}}|'\d{{2}})"
         r"|(?P<{p}num>\d{{1,2}})\s*[/.-]\s*(?P<{p}nyear>(?:19|20)\d{{2}})"
         r"|(?P<{p}year>(?:19|20)\d{{2}}))")
DATE_RANGE = re.compile(
    r"(?<![\d/])" + _DATE.format(p="s") + r"\s*(?:-|\u2010|\u2011|\u2012|\u2013|\u2014|\u2015|to|till|until)\s*"
    r"(?:" + _DATE.format(p="e") + r"|(?P<present>present|current|currently|now|till date|to date|today|ongoing))",
    re.IGNORECASE)


def _month_index(match: re.Match, prefix: str, *, end: bool) -> int | None:
    """Months since year 0 for one side of a range; a bare year counts from January (start) or to January (end)."""
    if match.group(f"{prefix}mon"):
        year = match.group(f"{prefix}myear")
        year = int(year) if len(year) == 4 else 2000 + int(year[1:])
        return year * 12 + _MONTHS[match.group(f"{prefix}mon").lower()[:3]] - 1
    if match.group(f"{prefix}num"):
        month = int(match.group(f"{prefix}num"))
        return int(match.group(f"{prefix}nyear")) * 12 + month - 1 if 1 <= month <= 12 else None
    if match.group(f"{prefix}year"):
        return int(match.group(f"{prefix}year")) * 12
    return None


def experience_from_dates(section: str, today: date | None = None) -> float | None:
    """Years worked from the date ranges in the Experience section; overlapping jobs count once.

    "Jan 2019 - Present", "03/2019 - 06/2021", "2019 - 2022". A range with months includes both end months
    (Jan-Dec 2019 is 12 months); a range of bare years counts whole years (2019-2022 is 3).
    """
    today = today or date.today()
    now = today.year * 12 + today.month - 1
    spans = []
    for match in DATE_RANGE.finditer(section):
        start = _month_index(match, "s", end=False)
        finish = now if match.group("present") else _month_index(match, "e", end=True)
        if start is None or finish is None:
            continue
        if match.group("emon") or match.group("enum") or match.group("present"):
            finish += 1  # the end month itself was worked
        if not (1950 * 12 <= start < finish <= now + 1):
            continue
        spans.append((start, finish))
    if not spans:
        return None
    months, current_start, current_end = 0, None, None
    for start, finish in sorted(spans):
        if current_end is None or start > current_end:
            if current_end is not None:
                months += current_end - current_start
            current_start, current_end = start, finish
        else:
            current_end = max(current_end, finish)
    months += current_end - current_start
    return round(min(months, 50 * 12) / 12, 1)


def experience_years(text: str, sections: dict[str, str], today: date | None = None) -> tuple[float | None, str | None]:
    """(years, how they were found): what the resume states first, otherwise the Experience section's dates."""
    stated = [match for pattern in STATED_EXPERIENCE for match in pattern.finditer(text)]
    for match in sorted(stated, key=lambda m: m.start()):
        raw = match.group(1).lower()
        value = float(_NUMBER_WORDS.get(raw, raw) if raw in _NUMBER_WORDS else raw)
        if 0 < value <= 50:
            return value, "stated"
    computed = experience_from_dates(sections.get("experience", ""), today)
    return (computed, "dates") if computed else (None, None)


def parse_resume(text: str, today: date | None = None) -> dict:
    sections = split_resume_sections(text)
    years, years_source = experience_years(text, sections, today)
    education_section = sections.get("education", "")
    education_lines = [
        line.strip()[:500]
        for line in text.splitlines()
        if any(term in line.lower() for term in ("bachelor", "master", "ph.d", "b.sc", "m.sc", "degree", "university", "college"))
    ]
    return {
        "email": (EMAIL_RE.search(text).group(0) if EMAIL_RE.search(text) else None),
        "phone": (PHONE_RE.search(text).group(0).strip() if PHONE_RE.search(text) else None),
        "skills": extract_skills(text, sections),
        "experience_years": years,
        "experience_years_source": years_source,  # "stated", "dates" (worked out from the job dates) or None
        "education": education_section[:1_500] or "\n".join(education_lines[:10]) or None,
        "experience": sections.get("experience", "")[:12_000],
        "projects": sections.get("projects", "")[:12_000],
        "internships": sections.get("internships", "")[:12_000],
        "certifications": sections.get("certifications", "")[:6_000],
    }


SECTION_NAMES = {
    "internships": ("internship", "internships", "industrial training", "industrial experience", "trainee", "apprenticeship"),
    "experience": ("experience", "employment", "work history", "professional experience", "work experience",
                   "employment history", "career history", "professional background", "work"),
    "projects": ("projects", "project", "selected work", "portfolio", "academic projects", "personal projects",
                 "key projects", "technical projects", "project experience"),
    "education": ("education", "academic", "academics", "academic background", "qualifications",
                  "educational qualifications", "academic qualifications"),
    "certifications": ("certifications", "certificates", "licenses", "courses", "training and certifications"),
    "skills": ("skills", "technologies", "technical stack", "technical skills", "core competencies", "tech stack",
               "tools", "tools and technologies", "key skills", "skills summary", "areas of expertise"),
}
HEADING_LAST_WORDS = {
    "skills": "skills", "skill": "skills", "technologies": "skills", "competencies": "skills",
    "experience": "experience", "projects": "projects", "internships": "internships", "internship": "internships",
    "education": "education", "certifications": "certifications", "certificates": "certifications",
}


def _heading_section(line: str) -> str | None:
    """Map a heading line such as 'TECHNICAL SKILLS:' or 'Academic Projects' to a section name."""
    stripped = line.strip()
    if not stripped or len(stripped) > 60:
        return None
    heading = re.sub(r"[^a-z& ]+", " ", stripped.lower()).replace("&", " and ")
    heading = re.sub(r"\s+", " ", heading).strip()
    words = heading.split()
    if not words or len(words) > 5:
        return None
    for name, aliases in SECTION_NAMES.items():
        if heading in aliases:
            return name
    if len(words) <= 4 and words[-1] in HEADING_LAST_WORDS and not stripped.endswith("."):
        # e.g. "Work Experience in Retail", "Key Technical Skills" - short title-like lines only.
        return HEADING_LAST_WORDS[words[-1]]
    return None


def split_resume_sections(text: str) -> dict[str, str]:
    current = "general"
    sections: dict[str, list[str]] = {current: []}
    for line in text.splitlines():
        matched = _heading_section(line)
        if matched:
            current = matched
            sections.setdefault(current, [])
        elif line.strip():
            sections.setdefault(current, []).append(line.strip())

    return {
        name: "\n".join(dict.fromkeys(lines))
        for name, lines in sections.items()
        if lines
    }


def extract_skills(text: str, sections: dict[str, str]) -> list[str]:
    """Skills from the skills section (any skill, not a fixed list) plus well-known terms found anywhere."""
    from app.services.skills import canonical, find_skill, split_skill_list

    found = split_skill_list(sections.get("skills", ""))
    found += [canonical(term) for term in SKILL_TERMS if find_skill(text, term) and find_skill(text, term)[0] != "fuzzy"]
    return sorted(dict.fromkeys(found))[:80]


def resume_chunks(text: str, max_characters: int = 1_200) -> list[dict[str, str]]:
    chunks: list[dict[str, str]] = []
    for section, content in split_resume_sections(text).items():
        paragraphs = [part.strip() for part in re.split(r"\n{2,}", content) if part.strip()]
        buffer = ""
        index = 0
        for paragraph in paragraphs:
            if len(paragraph) > max_characters:
                if buffer:
                    chunks.append({"section": section, "chunk_id": str(index), "text": buffer})
                    index += 1
                    buffer = ""
                for start in range(0, len(paragraph), max_characters):
                    chunk = paragraph[start:start + max_characters].strip()
                    if chunk:
                        chunks.append({"section": section, "chunk_id": str(index), "text": chunk})
                        index += 1
            elif len(buffer) + len(paragraph) + 2 > max_characters:
                chunks.append({"section": section, "chunk_id": str(index), "text": buffer})
                index += 1
                buffer = paragraph
            else:
                buffer = f"{buffer}\n\n{paragraph}".strip()
        if buffer:
            chunks.append({"section": section, "chunk_id": str(index), "text": buffer})
    return chunks
