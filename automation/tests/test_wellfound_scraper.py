from pathlib import Path

from automation.scrapers.sources.wellfound import WellfoundScraper


FIXTURE_PATH = (
    Path(__file__).parent / "fixtures" / "wellfound_sample.html"
)


def test_wellfound_parses_job_details():
    html = FIXTURE_PATH.read_text(encoding="utf-8")

    scraper = WellfoundScraper(
        source_id="wellfound",
        base_url="https://wellfound.com",
    )

    jobs = scraper.parse(html)

    assert len(jobs) == 2

    job = jobs[0]

    assert job["organization_name"] == "TechNova"
    assert job["title"] == "Junior Python Developer"
    assert job["location"] == "Pune, India"
    assert job["experience_min"] == 0
    assert job["experience_max"] == 0
    assert job["source_url"] == (
        "https://wellfound.com/jobs/junior-python-developer"
    )
    assert job["source_name"] == "wellfound"
    assert job["salary_text"] == "₹3L - ₹5L"