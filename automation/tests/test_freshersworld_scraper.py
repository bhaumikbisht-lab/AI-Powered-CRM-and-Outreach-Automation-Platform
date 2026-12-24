
from pathlib import Path

import automation.scrapers.sources.freshersworld as freshersworld_module
from automation.scrapers.normalizer import normalize_salary
from automation.scrapers.sources.freshersworld import (
    FreshersworldScraper,
    JobHTMLParser,
)


def test_freshersworld_scraper_parses_fixture():
    fixture_path = (
        Path(__file__).parent
        / "fixtures"
        / "freshersworld_sample.html"
    )

    html = fixture_path.read_text(encoding="utf-8")

    scraper = FreshersworldScraper(
        source_id="freshersworld",
        base_url="https://www.freshersworld.com",
    )

    jobs = scraper.parse(html)

    assert len(jobs) == 2

    first_job = jobs[0]

    assert first_job["organization_name"] == "ABC Technologies"
    assert first_job["title"] == "Python Developer Intern"
    assert first_job["description"] == (
        "Looking for freshers with basic Python knowledge."
    )
    assert first_job["experience_min"] == 0
    assert first_job["experience_max"] == 0
    assert first_job["salary_text"] == normalize_salary("₹15,000 per month")["normalized"]
    assert first_job["location"] == "Hyderabad"
    assert first_job["source_name"] == "freshersworld"
    assert first_job["source_url"].endswith(
        "/job/python-developer-intern"
    )
    assert set(first_job) == {
        "organization_name",
        "title",
        "description",
        "experience_min",
        "experience_max",
        "salary_text",
        "location",
        "source_url",
        "source_name",
    }

    second_job = jobs[1]
    assert second_job["organization_name"] == "XYZ Solutions"
    assert second_job["title"] == "Software Engineer Trainee"
    assert second_job["description"] == (
        "Entry-level software development opportunity."
    )
    assert second_job["experience_min"] == 0
    assert second_job["experience_max"] == 1
    assert second_job["salary_text"] == normalize_salary("₹3-4 LPA")["normalized"]
    assert second_job["location"] == "Bangalore"
    assert second_job["source_url"].endswith(
        "/job/software-engineer-trainee"
    )


def test_freshersworld_scraper_is_registered():
    from automation.scrapers.registry import _SCRAPER_CLASS_MAP

    assert _SCRAPER_CLASS_MAP["freshersworld"] is FreshersworldScraper


def test_self_closing_tag_inside_job_card_does_not_close_card():
    html = """
    <div class="job-card">
        <span class="title">Python Developer</span>
        <svg />
        <path />
        <span class="company">ABC Technologies</span>
        <span class="location">Hyderabad</span>
    </div>
    """

    parser = JobHTMLParser()
    parser.feed(html)
    parser.close()

    assert len(parser.jobs) == 1
    assert parser.jobs[0]["title"] == "Python Developer"
    assert parser.jobs[0]["organization_name"] == "ABC Technologies"
    assert parser.jobs[0]["location"] == "Hyderabad"


def test_empty_invalid_and_titleless_listings_are_ignored():
    scraper = FreshersworldScraper(
        source_id="freshersworld",
        base_url="https://www.freshersworld.com",
    )

    assert scraper.parse("") == []
    assert scraper.parse("<div class='job-card'><span>") == []
    assert scraper.parse(
        '<div class="job-card"><span class="company">ABC Technologies</span></div>'
    ) == []


def test_missing_optional_fields_and_source_url_are_none():
    html = """
    <div class="job-card">
        <span class="title">Python Developer</span>
    </div>
    """

    scraper = FreshersworldScraper(
        source_id="freshersworld",
        base_url="https://www.freshersworld.com/jobs",
    )
    job = scraper.parse(html)[0]

    assert job["organization_name"] is None
    assert job["description"] is None
    assert job["experience_min"] is None
    assert job["experience_max"] is None
    assert job["salary_text"] is None
    assert job["location"] is None
    assert job["source_url"] is None


def test_salary_uses_original_key_when_normalized_key_is_missing(monkeypatch):
    monkeypatch.setattr(
        freshersworld_module,
        "normalize_salary",
        lambda _: {"original": "₹ 15,000 per month"},
    )
    html = """
    <div class="job-card">
        <span class="title">Python Developer</span>
        <span class="salary">₹ 15,000 per month</span>
    </div>
    """

    scraper = FreshersworldScraper(
        source_id="freshersworld",
        base_url="https://www.freshersworld.com",
    )

    assert scraper.parse(html)[0]["salary_text"] == "₹ 15,000 per month"


def test_absolute_source_url_is_preserved():
    html = """
    <div class="job-card">
        <span class="title">Python Developer</span>
        <a href="https://jobs.example.com/python-developer">View job</a>
    </div>
    """

    scraper = FreshersworldScraper(
        source_id="freshersworld",
        base_url="https://www.freshersworld.com",
    )

    assert scraper.parse(html)[0]["source_url"] == (
        "https://jobs.example.com/python-developer"
    )
