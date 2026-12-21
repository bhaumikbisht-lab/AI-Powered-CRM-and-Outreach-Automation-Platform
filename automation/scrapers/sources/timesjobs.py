"""
TimesJobs Fresher Job Scraper (BE-72).

Extracts public fresher/entry-level job listings from TimesJobs via its
public search API (JSON) and also supports parsing rendered TimesJobs HTML
for offline fixtures and fallback pages.
"""

import html
import json
import logging
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import requests

from automation.scrapers.base import (
    AccessDeniedError,
    BaseScraper,
    NetworkTimeoutError,
    RateLimitedError,
    SelectorNotFoundError,
)
from automation.scrapers.normalizer import (
    normalize_experience,
    normalize_location,
    normalize_salary,
)
from automation.scrapers.registry import register_scraper

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://www.timesjobs.com"
SEARCH_API_URL = "https://tjapi.timesjobs.com/search/api/v1/search/jobs/list"

DEFAULT_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (compatible; AI-Powered-CRM-Outreach/1.0; "
        "+https://github.com/SriGowri20/AI-Powered-CRM-and-Outreach-Automation-Platform)"
    ),
}

_LI_CLASS_TO_FIELD = {
    "experience": "experience",
    "salary": "salary",
    "location": "location",
    "job-description": "description",
}


def _clean_text(raw: Optional[str]) -> str:
    """Decodes HTML entities and collapses extra whitespace."""
    if not raw or not isinstance(raw, str):
        return ""
    unescaped = html.unescape(html.unescape(raw))
    return re.sub(r"\s+", " ", unescaped).strip()


def _parse_api_experience(
    exp_from: Any,
    exp_to: Any,
) -> Tuple[Optional[int], Optional[int]]:
    """Extracts integer (min, max) experience years from TimesJobs API fields."""
    try:
        min_val = int(exp_from) if exp_from is not None else None
        max_val = int(exp_to) if exp_to is not None else None
    except (ValueError, TypeError):
        return None, None

    if min_val is not None and max_val is not None:
        return (min_val, max_val) if min_val <= max_val else (None, None)
    if min_val is not None:
        return min_val, min_val
    if max_val is not None:
        return 0, max_val
    return None, None


def _format_api_salary(
    low_salary: Any,
    high_salary: Any,
    currency: Optional[str] = "INR",
) -> Optional[str]:
    """Formats numeric API salary fields into a raw string for normalizer.py."""
    try:
        low = int(low_salary) if low_salary is not None else -1
        high = int(high_salary) if high_salary is not None else -1
    except (ValueError, TypeError):
        return None

    if low <= 0 and high <= 0:
        return None

    curr = (currency or "INR").strip().upper()
    symbol = "₹" if curr == "INR" else f"{curr} "

    if low > 0 and high > 0 and low != high:
        return f"{symbol}{low:,} - {symbol}{high:,}"
    value = low if low > 0 else high
    return f"{symbol}{value:,}"


class _TimesJobsHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser for TimesJobs job listing cards."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.jobs: List[Dict[str, str]] = []
        self._in_card = False
        self._li_depth = 0
        self._in_h2 = False
        self._in_label = False
        self._active_field: Optional[str] = None
        self._current: Optional[Dict[str, Any]] = None

    def _start_card(self) -> None:
        self._in_card = True
        self._li_depth = 1
        self._active_field = None
        self._current = {
            "title": [],
            "organization_name": [],
            "description": [],
            "experience": [],
            "salary": [],
            "location": [],
            "source_url": "",
        }

    def _finish_card(self) -> None:
        if self._current is not None:
            record = {
                key: (val if key == "source_url" else "".join(val))
                for key, val in self._current.items()
            }
            self.jobs.append(record)
        self._in_card = False
        self._li_depth = 0
        self._in_h2 = False
        self._in_label = False
        self._active_field = None
        self._current = None

    def _handle_li_start(self, classes: set) -> None:
        if not self._in_card:
            if "job-bx" in classes:
                self._start_card()
            return

        self._li_depth += 1
        for css_class, field_name in _LI_CLASS_TO_FIELD.items():
            if css_class in classes:
                self._active_field = field_name
                break

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag == "li":
            self._handle_li_start(classes)
            return

        if not self._in_card or self._current is None:
            return

        if tag == "h2":
            self._in_h2 = True
        elif tag == "a" and self._in_h2:
            self._current["source_url"] = (attr_map.get("href") or "").strip()
            self._active_field = "title"
        elif tag == "h3" and "joblist-comp-name" in classes:
            self._active_field = "organization_name"
        elif tag == "label":
            self._in_label = True

    def handle_endtag(self, tag: str) -> None:
        if not self._in_card:
            return

        if tag == "label":
            self._in_label = False
        elif tag == "h2":
            self._in_h2 = False
        elif tag == "a" and self._active_field == "title":
            self._active_field = None
        elif tag == "h3" and self._active_field == "organization_name":
            self._active_field = None
        elif tag == "li":
            if self._li_depth > 1:
                self._active_field = None
            self._li_depth -= 1
            if self._li_depth == 0:
                self._finish_card()

    def handle_data(self, data: str) -> None:
        if (
            self._in_card
            and self._current is not None
            and self._active_field
            and not self._in_label
        ):
            self._current[self._active_field].append(data)


class TimesJobsScraper(BaseScraper):
    """Scraper for public fresher/entry-level listings on TimesJobs."""

    SOURCE_NAME = "timesjobs"

    def __init__(
        self,
        source_id: str = "timesjobs",
        base_url: str = DEFAULT_BASE_URL,
        snapshot_dir: str = "snapshots",
        timeout: float = 15.0,
        keyword: str = "Fresher",
        experience: str = "0",
        page_size: int = 20,
    ) -> None:
        super().__init__(
            source_id=source_id,
            base_url=base_url,
            snapshot_dir=snapshot_dir,
        )
        self.timeout = timeout
        self.keyword = keyword
        self.experience = experience
        self.page_size = page_size

    def _build_search_payload(self, page: int = 1) -> Dict[str, Any]:
        """Builds the JSON request body expected by TimesJobs' search API."""
        return {
            "keyword": self.keyword,
            "location": "",
            "experience": self.experience,
            "page": str(page),
            "size": str(self.page_size),
            "company": "",
            "industry": "",
            "jobFunction": "",
            "jobFunctions": [],
        }

    def fetch(self, url: str) -> str:
        """Fetches raw job listing JSON from TimesJobs' public search API."""
        target_url = url if "tjapi.timesjobs.com" in url else SEARCH_API_URL
        payload = self._build_search_payload(page=1)

        try:
            response = requests.post(
                target_url,
                json=payload,
                headers=DEFAULT_HEADERS,
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise NetworkTimeoutError(f"TimesJobs request timed out: {exc}") from exc

        if response.status_code == 429:
            raise RateLimitedError("TimesJobs returned HTTP 429 Too Many Requests.")
        if response.status_code == 403:
            raise AccessDeniedError("TimesJobs returned HTTP 403 Forbidden.")

        response.raise_for_status()
        return response.text
    
    def _build_record(
        self,
        organization_name: str,
        title: str,
        description: str,
        exp_min: Optional[int],
        exp_max: Optional[int],
        raw_salary: Optional[str],
        raw_location: Optional[str],
        raw_url: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        """Normalizes raw extracted fields into a standardized lead record."""
        clean_title = _clean_text(title)
        clean_org = _clean_text(organization_name)
        if not clean_title or not clean_org:
            return None

        salary_info = normalize_salary(raw_salary)
        salary_text = salary_info["normalized"] if salary_info else None
        location = normalize_location(raw_location)

        clean_url = (raw_url or "").strip()
        source_url = urljoin(self.base_url, clean_url) if clean_url else self.base_url

        return {
            "organization_name": clean_org,
            "title": clean_title,
            "description": _clean_text(description),
            "experience_min": exp_min,
            "experience_max": exp_max,
            "salary_text": salary_text,
            "location": location,
            "source_url": source_url,
            "source_name": self.SOURCE_NAME,
        }

    def _parse_json(self, content: str) -> List[Dict[str, Any]]:
        """Parses TimesJobs JSON search API payloads."""
        try:
            payload = json.loads(content)
        except json.JSONDecodeError as exc:
            raise SelectorNotFoundError(f"Invalid JSON payload from TimesJobs: {exc}") from exc

        raw_jobs = payload.get("jobs", []) if isinstance(payload, dict) else payload
        if not isinstance(raw_jobs, list) or not raw_jobs:
            raise SelectorNotFoundError("No job records found in TimesJobs JSON response.")

        records: List[Dict[str, Any]] = []
        for item in raw_jobs:
            if not isinstance(item, dict):
                continue

            exp_min, exp_max = _parse_api_experience(
                item.get("experienceFrom"),
                item.get("experienceTo"),
            )
            raw_salary = _format_api_salary(
                item.get("lowSalary"),
                item.get("highSalary"),
                item.get("currency"),
            )

            raw_location = item.get("location") or ""
            job_type = (item.get("jobType") or "").strip()
            if job_type.lower() in {"remote", "hybrid"} and job_type.lower() not in raw_location.lower():
                raw_location = f"{raw_location} {job_type}".strip()

            record = self._build_record(
                organization_name=item.get("company") or item.get("hfCompany") or "",
                title=item.get("title") or "",
                description=item.get("description") or "",
                exp_min=exp_min,
                exp_max=exp_max,
                raw_salary=raw_salary,
                raw_location=raw_location,
                raw_url=item.get("jobDetailUrl"),
            )
            if record:
                records.append(record)

        if not records:
            raise SelectorNotFoundError("TimesJobs JSON contained no valid job records.")
        return records

    def _parse_html(self, content: str) -> List[Dict[str, Any]]:
        """Parses rendered TimesJobs HTML job cards."""
        parser = _TimesJobsHTMLParser()
        parser.feed(content)

        if not parser.jobs:
            raise SelectorNotFoundError("No TimesJobs job cards ('li.job-bx') found in HTML.")

        records: List[Dict[str, Any]] = []
        for card in parser.jobs:
            exp_range = normalize_experience(card.get("experience"))
            exp_min, exp_max = exp_range if exp_range else (None, None)

            record = self._build_record(
                organization_name=card.get("organization_name", ""),
                title=card.get("title", ""),
                description=card.get("description", ""),
                exp_min=exp_min,
                exp_max=exp_max,
                raw_salary=card.get("salary"),
                raw_location=card.get("location"),
                raw_url=card.get("source_url"),
            )
            if record:
                records.append(record)

        if not records:
            raise SelectorNotFoundError("TimesJobs HTML cards did not yield any valid job records.")
        return records

    def parse(self, content: str) -> List[Dict[str, Any]]:
        """Parses raw TimesJobs JSON or HTML into standardized lead dictionaries."""
        stripped = (content or "").strip()
        if not stripped:
            raise SelectorNotFoundError("Received empty response content from TimesJobs.")

        if stripped.startswith(("{", "[")):
            return self._parse_json(stripped)
        return self._parse_html(stripped)


register_scraper("timesjobs", TimesJobsScraper)
