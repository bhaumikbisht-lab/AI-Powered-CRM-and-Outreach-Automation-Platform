"""
Unit tests for TimesJobsScraper (BE-72).

Uses the offline HTML fixture (timesjobs_sample.html) and mocked HTTP responses
so all tests run fast and deterministically with zero network calls.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from automation.scrapers.base import (
    AccessDeniedError,
    NetworkTimeoutError,
    RateLimitedError,
    SelectorNotFoundError,
)
from automation.scrapers.registry import (
    get_scraper_class,
    is_source_approved,
)
from automation.scrapers.sources.timesjobs import TimesJobsScraper

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "timesjobs_sample.html"

REQUIRED_KEYS = {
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


@pytest.fixture
def sample_html() -> str:
    return FIXTURE_PATH.read_text(encoding="utf-8")


@pytest.fixture
def scraper(tmp_path: Path) -> TimesJobsScraper:
    return TimesJobsScraper(snapshot_dir=str(tmp_path / "snapshots"))


class TestTimesJobsHTMLParsing:
    def test_parses_all_fixture_cards(self, scraper: TimesJobsScraper, sample_html: str):
        records = scraper.parse(sample_html)
        assert len(records) == 3
        for record in records:
            assert REQUIRED_KEYS.issubset(record.keys())
            assert record["source_name"] == "timesjobs"

    def test_first_card_fields_and_salary(self, scraper: TimesJobsScraper, sample_html: str):
        first = scraper.parse(sample_html)[0]
        assert first["organization_name"] == "origin hr"
        assert first["title"] == "Fresher Recruiter"
        assert first["experience_min"] == 0
        assert first["experience_max"] == 5
        assert first["salary_text"] == "₹1,50,000 - 2,50,000 P.A."
        assert first["location"] == "Mumbai"
        assert "Mira Road" in first["description"]
        assert first["source_url"].startswith("https://www.timesjobs.com/job-detail/")

    def test_undisclosed_salary_and_html_entities(self, scraper: TimesJobsScraper, sample_html: str):
        second = scraper.parse(sample_html)[1]
        assert second["organization_name"] == "Reliance Jio Infocomm Ltd."
        assert second["salary_text"] is None
        assert second["experience_min"] == 0
        assert second["experience_max"] == 1
        assert "demos & walk-in" in second["description"]

    def test_fresher_remote_and_relative_url(self, scraper: TimesJobsScraper, sample_html: str):
        third = scraper.parse(sample_html)[2]
        assert third["organization_name"] == "Bajaj Finserv"
        assert third["experience_min"] == 0
        assert third["experience_max"] == 0
        assert third["location"] == "Pune (Remote)"
        assert '"REST API"' in third["description"]
        assert third["source_url"] == (
            "https://www.timesjobs.com/job-detail/"
            "graduate-software-trainee-bajaj-finserv-pune-0-0-years-jobid-81367240"
        )


class TestTimesJobsJSONParsing:
    def test_parses_api_json_response(self, scraper: TimesJobsScraper):
        payload = json.dumps(
            {
                "total": 2,
                "jobs": [
                    {
                        "company": "Reliance Jio Infocomm Ltd.",
                        "title": "Jio Point Sales Intern",
                        "description": "Eligibility &amp; Requirements for freshers.",
                        "experienceFrom": 0,
                        "experienceTo": 1,
                        "lowSalary": -1,
                        "highSalary": -1,
                        "currency": "INR",
                        "location": "Bengaluru",
                        "jobType": "Hybrid",
                        "jobDetailUrl": "https://www.timesjobs.com/job-detail/jio-123",
                    },
                    {
                        "company": "Acme Tech",
                        "title": "Junior Python Developer",
                        "description": "Build FastAPI services.",
                        "experienceFrom": 0,
                        "experienceTo": 2,
                        "lowSalary": 400000,
                        "highSalary": 600000,
                        "currency": "INR",
                        "location": "Pune",
                        "jobType": "Remote",
                        "jobDetailUrl": "/job-detail/acme-456",
                    },
                ],
            }
        )

        records = scraper.parse(payload)
        assert len(records) == 2

        assert records[0]["salary_text"] is None
        assert records[0]["location"] == "Bengaluru (Hybrid)"
        assert "Eligibility & Requirements" in records[0]["description"]
        assert records[0]["source_name"] == "timesjobs"

        assert records[1]["salary_text"] == "₹400,000 - ₹600,000"
        assert records[1]["location"] == "Pune (Remote)"
        assert records[1]["source_url"] == "https://www.timesjobs.com/job-detail/acme-456"


class TestTimesJobsErrorHandling:
    @pytest.mark.parametrize(
        "bad_content",
        [
            "",
            "<html><body><p>No listings here</p></body></html>",
            '{"jobs": []}',
            "{invalid json",
        ],
    )
    def test_parse_raises_selector_not_found(self, scraper: TimesJobsScraper, bad_content: str):
        with pytest.raises(SelectorNotFoundError):
            scraper.parse(bad_content)

    def test_fetch_returns_response_text(self, scraper: TimesJobsScraper):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = '{"jobs": []}'

        with patch("automation.scrapers.sources.timesjobs.requests.post", return_value=mock_response) as mock_post:
            result = scraper.fetch("https://www.timesjobs.com")
            assert result == '{"jobs": []}'
            mock_post.assert_called_once()

    def test_fetch_raises_rate_limited_on_429(self, scraper: TimesJobsScraper):
        mock_response = MagicMock(status_code=429)
        with patch("automation.scrapers.sources.timesjobs.requests.post", return_value=mock_response):
            with pytest.raises(RateLimitedError):
                scraper.fetch("https://www.timesjobs.com")

    def test_fetch_raises_access_denied_on_403(self, scraper: TimesJobsScraper):
        mock_response = MagicMock(status_code=403)
        with patch("automation.scrapers.sources.timesjobs.requests.post", return_value=mock_response):
            with pytest.raises(AccessDeniedError):
                scraper.fetch("https://www.timesjobs.com")

    def test_fetch_raises_network_timeout(self, scraper: TimesJobsScraper):
        with patch(
            "automation.scrapers.sources.timesjobs.requests.post",
            side_effect=requests.Timeout("timed out"),
        ):
            with pytest.raises(NetworkTimeoutError):
                scraper.fetch("https://www.timesjobs.com")

    def test_run_saves_snapshot_on_parse_failure(self, scraper: TimesJobsScraper, tmp_path: Path):
        with patch.object(scraper, "human_delay"), patch.object(
            scraper, "fetch", return_value="<html><body>Empty page</body></html>"
        ):
            result = scraper.run()

        assert result == []
        snapshot_file = tmp_path / "snapshots" / "timesjobs_selector_failure.html"
        assert snapshot_file.exists()
        assert snapshot_file.stat().st_size <= 50 * 1024


class TestTimesJobsRegistryIntegration:
    def test_timesjobs_is_approved_and_registered(self):
        assert is_source_approved("timesjobs") is True

        mock_cursor = MagicMock()
        mock_cursor.__enter__ = lambda s: s
        mock_cursor.__exit__ = MagicMock(return_value=False)
        mock_cursor.fetchall.return_value = [
            ("timesjobs", "TimesJobs", "https://www.timesjobs.com", True, "healthy")
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        resolved_cls = get_scraper_class("timesjobs", conn=mock_conn)
        assert resolved_cls is TimesJobsScraper