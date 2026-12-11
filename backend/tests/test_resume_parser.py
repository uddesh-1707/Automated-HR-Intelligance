from io import BytesIO

from docx import Document

from app.services.resume_parser import extract_text, parse_resume


def test_text_resume_extracts_only_present_details():
    content = b"Jordan Example\njordan@example.com\n6 years of experience\nPython, FastAPI"
    parsed = parse_resume(extract_text("resume.txt", content))
    assert parsed["email"] == "jordan@example.com"
    assert parsed["experience_years"] == 6
    assert "python" in parsed["skills"]
    assert parsed["education"] is None


def test_docx_resume_is_supported():
    document = Document()
    document.add_paragraph("Morgan Example")
    document.add_paragraph("morgan@example.com")
    stream = BytesIO()
    document.save(stream)
    text = extract_text("resume.docx", stream.getvalue())
    assert "Morgan Example" in text



# ---------------------------------------------------------------- experience and skills (2026-12-10 parser fixes)

from datetime import date  # noqa: E402

import pytest  # noqa: E402

from app.services.skills import split_skill_list  # noqa: E402

TODAY = date(2026, 12, 10)


@pytest.mark.parametrize("phrase, years", [
    ("5 years of experience", 5.0),
    ("5+ years experience", 5.0),
    ("3.5 years of experience", 3.5),  # used to read as 5
    ("Experience: 5 years", 5.0),
    ("Total experience - 6 yrs", 6.0),
    ("five years of experience", 5.0),
    ("6 years of hands-on industry experience", 6.0),
])
def test_stated_experience_in_its_usual_phrasings(phrase, years):
    parsed = parse_resume(phrase, today=TODAY)
    assert parsed["experience_years"] == years and parsed["experience_years_source"] == "stated"


@pytest.mark.parametrize("section, years", [
    ("Software Engineer, Acme\nJan 2022 - Present", 5.0),
    ("Dev, A  03/2018 - 06/2020\nDev, B  Jan 2021 \u2013 Dec 2022", 4.3),  # gap between jobs not counted
    ("A: 2019 - 2022\nB (part-time): Jan 2020 - Dec 2020", 3.0),  # overlapping jobs count once
])
def test_experience_worked_out_from_job_dates(section, years):
    parsed = parse_resume(f"EDUCATION\nB.Tech 2012 - 2016\nEXPERIENCE\n{section}", today=TODAY)
    assert parsed["experience_years"] == years and parsed["experience_years_source"] == "dates"


def test_stated_experience_wins_and_impossible_dates_are_ignored():
    assert parse_resume("SUMMARY\n7+ years of experience\nEXPERIENCE\nJan 2024 - Present", today=TODAY)["experience_years"] == 7
    assert parse_resume("EXPERIENCE\nDev 2030 - 2032\nDev 2022 - 2019", today=TODAY)["experience_years"] is None
    assert parse_resume("PROJECTS\nJan 2019 - Present: side project", today=TODAY)["experience_years"] is None


def test_skill_lists_keep_known_terms_and_drop_line_wrap_fragments():
    assert split_skill_list("Python, Quality Assurance (QA, Testing), CI/CD") == [
        "python", "quality assurance", "qa", "testing", "ci/cd"]
    assert split_skill_list("HTML/CSS | UI/UX | TCP/IP") == ["html", "css", "ui/ux", "tcp/ip"]
    assert split_skill_list("Test Strategy\nFundamentals, Continuous\nImprovement") == ["test strategy"]
    assert split_skill_list("Node.js (Express), C++, C#") == ["node.js", "express", "c++", "c#"]
