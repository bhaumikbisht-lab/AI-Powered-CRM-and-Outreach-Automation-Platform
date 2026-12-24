
from pathlib import Path

from automation.scrapers.sources.wellfound import WellfoundScraper
from automation.scrapers.normalizer import normalize_salary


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

    python_job = jobs[0]

    assert python_job["organization_name"] == "TechNova"
    assert python_job["title"] == "Junior Python Developer"
    assert python_job["location"] == "Pune, India"
    assert python_job["experience_min"] == 0
    assert python_job["experience_max"] == 0
    assert python_job["source_url"] == (
        "https://wellfound.com/jobs/junior-python-developer"
    )
    assert python_job["source_name"] == "wellfound"
    assert python_job["salary_text"] == (
        normalize_salary("₹3L - ₹5L")["normalized"]
    )

    java_job = jobs[1]

    assert java_job["organization_name"] == "TechNova"
    assert java_job["title"] == "Junior Java Developer"
    assert java_job["location"] == "India (Remote)"
    assert java_job["experience_min"] == 0
    assert java_job["experience_max"] == 1
    assert java_job["source_url"] == (
        "https://wellfound.com/jobs/junior-java-developer"
    )
    assert java_job["source_name"] == "wellfound"
    assert java_job["salary_text"] == (
        normalize_salary("₹4L - ₹6L")["normalized"]
    )


def test_wellfound_does_not_duplicate_startup_without_own_job():
    fixture_path = (
        Path(__file__).parent
        / "fixtures"
        / "wellfound_nested_only.html"
    )

    html = fixture_path.read_text(encoding="utf-8")

    scraper = WellfoundScraper(
        source_id="wellfound",
        base_url="https://wellfound.com",
    )

    jobs = scraper.parse(html)

    assert len(jobs) == 1
    assert jobs[0]["organization_name"] == "CodeWorks"
    assert jobs[0]["title"] == "Junior Backend Developer"
    assert jobs[0]["source_url"] == (
        "https://wellfound.com/jobs/junior-backend-developer"
    )


def test_wellfound_normalizes_relative_and_absolute_links():
    html = """
    <div data-test="StartupResult">
        <div data-test="StartupName">CodeWorks</div>
        <div data-test="JobListing">
            <h3 data-test="JobTitle">Backend Engineer</h3>
            <a href="jobs/backend-engineer">View Job</a>
        </div>
    </div>
    """

    jobs = WellfoundScraper(
        source_id="wellfound",
        base_url="https://wellfound.com",
    ).parse(html)

    assert jobs[0]["source_url"] == "https://wellfound.com/jobs/backend-engineer"
