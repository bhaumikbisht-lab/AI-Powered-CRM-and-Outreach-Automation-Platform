
from html.parser import HTMLParser
from urllib.request import Request, urlopen
from urllib.parse import urljoin

from automation.scrapers.base import (
    BaseScraper,
    AccessDeniedError,
    RateLimitedError,
    NetworkTimeoutError,
)
from automation.scrapers.normalizer import (
    normalize_experience,
    normalize_salary,
    normalize_location,
)


class JobHTMLParser(HTMLParser):
    """Extract job information from HTML."""

    VOID_TAGS = {
        "area", "base", "br", "col", "embed", "hr",
        "img", "input", "link", "meta", "param",
        "source", "track", "wbr",
    }

    def __init__(self):
        super().__init__()
        self.jobs = []
        self.current_job = None
        self.card_depth = 0
        self.field_stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").lower().split()

        is_card = (
            tag in ("div", "article", "li")
            and any(
                name in classes
                for name in ("job-card", "job-listing", "job-item")
            )
        )

        if is_card and self.current_job is None:
            self.current_job = {
                "organization_name": None,
                "title": None,
                "description": None,
                "experience": None,
                "salary": None,
                "location": None,
                "source_url": None,
                "source_name": "freshersworld",
            }
            self.card_depth = 1

        elif self.current_job is not None:
            if tag not in self.VOID_TAGS:
                self.card_depth += 1

        if self.current_job is None:
            return

        field = None

        if "company" in classes or "organization" in classes:
            field = "organization_name"
        elif "title" in classes or "designation" in classes:
            field = "title"
        elif "description" in classes or "details" in classes:
            field = "description"
        elif "experience" in classes:
            field = "experience"
        elif "salary" in classes:
            field = "salary"
        elif "location" in classes:
            field = "location"

        if tag not in self.VOID_TAGS:
            self.field_stack.append(field)

        if tag == "a" and attrs.get("href"):
            if not self.current_job["source_url"]:
                self.current_job["source_url"] = attrs["href"]

    def handle_data(self, data):
        if self.current_job is None:
            return

        value = data.strip()
        if not value:
            return

        for field in reversed(self.field_stack):
            if field:
                existing = self.current_job[field]
                self.current_job[field] = (
                    f"{existing} {value}".strip() if existing else value
                )
                break

    def handle_endtag(self, tag):
        if self.current_job is None:
            return

        if tag not in self.VOID_TAGS and self.field_stack:
            self.field_stack.pop()

        self.card_depth -= 1

        if self.card_depth == 0:
            if self.current_job["title"]:
                self.jobs.append(self.current_job)

            self.current_job = None
            self.field_stack = []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID_TAGS:
            self.handle_endtag(tag)


class FreshersworldScraper(BaseScraper):
    """Scraper for public Freshersworld job listings."""

    def fetch(self, url: str) -> str:
        request = Request(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
        )

        try:
            with urlopen(request, timeout=15) as response:
                return response.read().decode(
                    "utf-8",
                    errors="replace",
                )

        except Exception as error:
            if getattr(error, "code", None) == 429:
                raise RateLimitedError(
                    "Freshersworld rate limit reached"
                )

            if getattr(error, "code", None) in (401, 403):
                raise AccessDeniedError(
                    "Freshersworld access denied"
                )

            if isinstance(error, TimeoutError):
                raise NetworkTimeoutError(
                    "Freshersworld request timed out"
                )

            raise

    def parse(self, content: str) -> list:
        parser = JobHTMLParser()
        parser.feed(content)
        parser.close()

        results = []

        for job in parser.jobs:
            experience = normalize_experience(job["experience"])
            salary = normalize_salary(job["salary"])
            location = normalize_location(job["location"])

            job["experience_min"] = (
                experience[0] if experience else None
            )
            job["experience_max"] = (
                experience[1] if experience else None
            )
            job["salary_text"] = (
                salary.get("normalized") or salary.get("original")
                if salary
                else None
            )
            job["location"] = location

            job.pop("experience")
            job.pop("salary")

            if job["source_url"]:
                job["source_url"] = urljoin(
                    self.base_url,
                    job["source_url"],
                )

            results.append(job)

        return results


from automation.scrapers.registry import register_scraper

register_scraper("freshersworld", FreshersworldScraper)
