
import logging
import re
from typing import Any, Dict, List
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from automation.scrapers.normalizer import normalize_experience
from automation.scrapers.base import (
    BaseScraper,
    RateLimitedError,
    AccessDeniedError,
    NetworkTimeoutError,
)
from automation.scrapers.registry import register_scraper

logger = logging.getLogger(__name__)


class CutshortScraper(BaseScraper):
    base_url = "https://cutshort.io"

    def fetch(self, base_url: str) -> str:
        """Fetch HTML from Cutshort."""

        try:
            response = requests.get(
                base_url,
                timeout=30,
                headers={"User-Agent": "Mozilla/5.0"},
            )

            if response.status_code == 429:
                raise RateLimitedError("Rate limit reached")

            if response.status_code == 403:
                raise AccessDeniedError("Access denied")

            response.raise_for_status()
            return response.text

        except requests.exceptions.Timeout as exc:
            raise NetworkTimeoutError("Request timed out") from exc

    def _get_text(self, element) -> str:
        """Extract text and normalize whitespace."""

        if element is None:
            return ""

        text = element.get_text(separator=" ", strip=True)
        return re.sub(r"\s+", " ", text).strip()

    def parse(self, content: str) -> List[Dict[str, Any]]:
        """Parse Cutshort job listings."""

        if not content or not content.strip():
            return []

        soup = BeautifulSoup(content, "html.parser")
        jobs = []

        non_tech_keywords = [
            "marketing",
            "sales executive",
            "business development",
            "human resources",
            "recruiter",
            "accountant",
            "customer support",
        ]

        for card in soup.select(".job-card"):
            title = self._get_text(card.select_one("h2, h3"))

            if not title:
                continue

            # Exclude senior positions.
            if re.search(
                r"\b(senior|sr\.?|lead|principal|staff|director|head)\b",
                title,
                re.IGNORECASE,
            ):
                continue

            # Exclude non-technical positions.
            if any(word in title.lower() for word in non_tech_keywords):
                continue

            organization_name = (
                self._get_text(card.select_one(".company-name")) or None
            )

            description = (
                self._get_text(card.select_one(".description")) or None
            )

            # Normalize experience only once.
            experience = normalize_experience(description or "")

            experience_min, experience_max = (
                experience if experience is not None else (None, None)
            )

            # Keep entry-level jobs with a maximum of 2 years.
            if experience_max is not None and experience_max > 2:
                continue

            salary_text = (
                self._get_text(card.select_one(".salary")) or None
            )

            location = (
                self._get_text(card.select_one(".location")) or None
            )

            link = card.select_one("a[href]")

            source_url = (
                urljoin(self.base_url, link["href"])
                if link else None
            )

            jobs.append({
                "organization_name": organization_name,
                "title": title,
                "description": description,
                "experience_min": experience_min,
                "experience_max": experience_max,
                "salary_text": salary_text,
                "location": location,
                "source_url": source_url,
                "source_name": "cutshort",
            })

        return jobs


# Register Cutshort scraper.
register_scraper("cutshort", CutshortScraper)
