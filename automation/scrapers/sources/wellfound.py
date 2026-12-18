
"""
Wellfound job scraper.

Extracts publicly available job listings from Wellfound.
"""

import logging
import requests
from typing import Any, Dict, List

from automation.scrapers.base import BaseScraper
from automation.scrapers.normalizer import (
    normalize_experience,
    normalize_location,
    normalize_salary,
)

logger = logging.getLogger(__name__)


class WellfoundScraper(BaseScraper):
    """Scraper for publicly accessible Wellfound job listings."""

    def __init__(
        self,
        source_id: str,
        base_url: str,
        snapshot_dir: str = "snapshots",
    ):
        super().__init__(source_id, base_url, snapshot_dir)
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (compatible; JobResearchBot/1.0)"
        })

    def fetch(self, url: str) -> str:
        """Fetch publicly accessible job listing HTML."""
        response = self.session.get(url, timeout=20)
        response.raise_for_status()
        return response.text

    def parse(self, content: str) -> List[Dict[str, Any]]:
        """Extract all job listings from Wellfound HTML."""
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(content, "html.parser")
        jobs = []

        startup_cards = soup.select('[data-test="StartupResult"]')

        # Fallback when individual job cards are present.
        if not startup_cards:
            startup_cards = soup.select(
                '[data-test="JobListing"], div[class*="JobListing"]'
            )

        for startup in startup_cards:
            company_tag = startup.select_one(
                '[data-test="StartupName"], [data-test="CompanyName"]'
            )

            nested_job_cards = startup.select(
                '[data-test="JobListing"]'
            )

            def get_own_element(card, selector):
                """Find an element outside nested JobListing cards."""
                for element in card.select(selector):
                    if not any(
                        parent.get("data-test") == "JobListing"
                        for parent in element.parents
                        if parent is not card
                    ):
                        return element
                return None

            # Include the startup's own job only if it has its own title.
            job_cards = []

            if get_own_element(
                startup, '[data-test="JobTitle"], h2, h3'
            ):
                job_cards.append(startup)

            # Also include all nested jobs.
            job_cards.extend(nested_job_cards)

            for card in job_cards:
                title_tag = get_own_element(
                    card, '[data-test="JobTitle"], h2, h3'
                )

                current_company = get_own_element(
                    card,
                    '[data-test="StartupName"], [data-test="CompanyName"]'
                ) or company_tag

                if not title_tag or not current_company:
                    continue

                location_tag = get_own_element(
                    card,
                    '[data-test="JobLocation"], [class*="location"]'
                )

                salary_tag = get_own_element(
                    card,
                    '[data-test="Compensation"], [class*="salary"]'
                )

                experience_tag = get_own_element(
                    card,
                    '[data-test="Experience"], [class*="experience"]'
                )

                link_tag = get_own_element(card, "a[href]")

                title = title_tag.get_text(" ", strip=True)
                organization = current_company.get_text(" ", strip=True)

                location_text = (
                    location_tag.get_text(" ", strip=True)
                    if location_tag else None
                )

                salary_text = (
                    salary_tag.get_text(" ", strip=True)
                    if salary_tag else None
                )

                experience_text = (
                    experience_tag.get_text(" ", strip=True)
                    if experience_tag else None
                )

                experience = normalize_experience(experience_text)
                salary = normalize_salary(salary_text)
                location = normalize_location(location_text)

                if salary:
                    salary_text = salary["normalized"]

                source_url = (
                    link_tag.get("href") if link_tag else None
                )

                if source_url and source_url.startswith("/"):
                    source_url = "https://wellfound.com" + source_url

                jobs.append({
                    "organization_name": organization,
                    "title": title,
                    "description": card.get_text(" ", strip=True),
                    "experience_min": experience[0] if experience else None,
                    "experience_max": experience[1] if experience else None,
                    "salary_text": salary_text,
                    "location": location,
                    "source_url": source_url,
                    "source_name": "wellfound",
                })

        return jobs
