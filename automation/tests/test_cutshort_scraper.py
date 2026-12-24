
from pathlib import Path
from unittest.mock import MagicMock

from automation.scrapers.normalizer import normalize_experience
from automation.scrapers.sources.cutshort import CutshortScraper
from automation.scrapers.registry import get_scraper_class

FIXTURE_PATH = (
    Path(__file__).parent
    / "fixtures"
    / "cutshort_sample.html"
)


def create_scraper():
    return CutshortScraper(
        source_id="cutshort",
        base_url="https://cutshort.io"
    )


def test_parse_cutshort_jobs():
    scraper = create_scraper()

    content = FIXTURE_PATH.read_text(encoding="utf-8")
    jobs = scraper.parse(content)

    assert len(jobs) == 2

    job = jobs[0]

    assert job["organization_name"] == "Example Technologies"
    assert job["title"] == "Junior Python Developer"

    assert job["description"] == (
        "Looking for a Python developer. "
        "Experience required: 0-2 years."
    )

    assert job["experience_min"] == 0.0
    assert job["experience_max"] == 2.0

    assert job["salary_text"] == "3-6 LPA"
    assert job["location"] == "Bangalore"

    assert job["source_url"] == (
        "https://cutshort.io/jobs/junior-python-developer"
    )

    assert job["source_name"] == "cutshort"


def test_fresher_job_is_included():
    scraper = create_scraper()

    content = FIXTURE_PATH.read_text(encoding="utf-8")
    jobs = scraper.parse(content)

    fresher_job = next(
        job for job in jobs
        if job["title"] == "Fresher Software Engineer"
    )

    assert fresher_job["experience_min"] == 0
    assert fresher_job["experience_max"] == 0


def test_senior_jobs_are_excluded():
    scraper = create_scraper()

    content = FIXTURE_PATH.read_text(encoding="utf-8")
    jobs = scraper.parse(content)

    titles = [job["title"] for job in jobs]

    assert "Senior Backend Developer" not in titles


def test_non_tech_jobs_are_excluded():
    scraper = create_scraper()

    content = FIXTURE_PATH.read_text(encoding="utf-8")
    jobs = scraper.parse(content)

    titles = [job["title"] for job in jobs]

    assert "Marketing Executive" not in titles


def test_extract_experience_range():
    assert normalize_experience(
        "Experience: 1-2 years"
    ) == (1.0, 2.0)

    assert normalize_experience(
        "Experience: 1 to 3 years"
    ) == (1.0, 3.0)


def test_extract_single_experience():
    assert normalize_experience(
        "Requires 2 years experience"
    ) == (2.0, 2.0)


def test_missing_experience():
    assert normalize_experience(
        "Fresher"
    ) == (0, 0)


def test_empty_html():
    scraper = create_scraper()

    assert scraper.parse("") == []


def test_missing_optional_fields():
    scraper = create_scraper()

    html = """
    <div class="job-card">
        <h2>Junior Python Developer</h2>
        <a href="/jobs/python-developer">View Job</a>
    </div>
    """

    jobs = scraper.parse(html)

    assert len(jobs) == 1

    assert jobs[0]["organization_name"] is None
    assert jobs[0]["salary_text"] is None
    assert jobs[0]["location"] is None

def test_cutshort_is_registered():
    mock_conn = MagicMock()

    mock_cursor = mock_conn.cursor.return_value

    # Fix context manager behavior
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.__exit__.return_value = False

    mock_cursor.fetchall.return_value = [
        (
            "cutshort",
            "Cutshort",
            "https://cutshort.io/",
            True,
            "healthy",
        )
    ]

    scraper_class = get_scraper_class(
        "cutshort",
        conn=mock_conn,
    )

    assert scraper_class is CutshortScraper
