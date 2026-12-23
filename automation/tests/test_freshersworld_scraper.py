
from pathlib import Path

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
    assert first_job["experience_min"] == 0
    assert first_job["experience_max"] == 0
    assert first_job["salary_text"] == normalize_salary("₹15,000 per month")["normalized"]
    assert first_job["location"] == "Hyderabad"
    assert first_job["source_name"] == "freshersworld"
    assert first_job["source_url"].endswith(
        "/job/python-developer-intern"
    )


def test_freshersworld_scraper_is_registered():
    from automation.scrapers.registry import _SCRAPER_CLASS_MAP

    assert _SCRAPER_CLASS_MAP["freshersworld"] is FreshersworldScraper


def test_self_closing_tag_inside_job_card_does_not_close_card():
    html = """
    <div class="job-card">
        <span class="title">Python Developer</span>
        <svg />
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
