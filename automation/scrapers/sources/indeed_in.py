"""
Indeed India public-listings scraper (BE-74).

Reads the public fresher / entry-level search-results page of in.indeed.com.
It never tries to get past Cloudflare, login walls or CAPTCHAs: a challenge or
login page raises AccessDeniedError, which BaseScraper.run() turns into [].

How it works
  1. The HTML is turned into a small element tree (stdlib ``html.parser``, so no
     new dependency). Like a browser, an end tag closes any unclosed elements
     inside it, so one sloppy card cannot swallow the cards after it.
  2. Every ``div.job_seen_beacon`` is one card. Each field is read with a short,
     ordered list of selectors (``_SELECTORS``). When Indeed renames a class,
     that table is the only place to edit.
  3. Indeed-specific quirks live in this file; generic cleanup of experience,
     salary and location is delegated to ``automation.scrapers.normalizer``.
"""

import logging
import re
import socket
from html.parser import HTMLParser
from typing import Any, Dict, FrozenSet, Iterator, List, Optional, Tuple
from urllib import error, request
from urllib.parse import parse_qs, quote, urljoin, urlparse

from automation.scrapers.base import (
    AccessDeniedError,
    BaseScraper,
    NetworkTimeoutError,
    RateLimitedError,
    ScraperException,
    SelectorNotFoundError,
)
from automation.scrapers.normalizer import (
    normalize_experience,
    normalize_location,
    normalize_salary,
)

logger = logging.getLogger(__name__)

SOURCE_NAME = "indeed_in"
DEFAULT_BASE_URL = "https://in.indeed.com/jobs?q=fresher&l=India"

# Identify ourselves honestly instead of impersonating a browser.
USER_AGENT = "Mozilla/5.0 (compatible; PublicListingsBot/1.0)"
TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 5 * 1024 * 1024

# --------------------------------------------------------------------------
# Indeed markup. This block is what changes when Indeed changes its HTML.
# --------------------------------------------------------------------------
_CARD_CLASS = "job_seen_beacon"
_TITLE_LINK_CLASS = "jcs-jobtitle"
_TITLE_WRAPPER_CLASS = "jobtitle"

# (attribute, value) pairs, tried in order; "class" matches one class token.
# Salary deliberately ignores Indeed's generic "attribute_snippet_testid" chips,
# because those also hold things like "Full-time" and "8 hour shift".
_SELECTORS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "organization": (("data-testid", "company-name"), ("class", "companyname")),
    "location": (("data-testid", "text-location"), ("class", "companylocation")),
    "salary": (("class", "salary-snippet-container"), ("class", "salary-snippet")),
    "snippet": (("class", "job-snippet"),),
    "experience": (("class", "experience-snippet"),),
}

_EMPTY_RESULTS_CLASS = "jobsearch-noresult-messagecontainer"
_EMPTY_RESULTS_TEXT = "did not match any jobs"
_CHALLENGE_PHRASES = (
    "verify you are human",
    "checking your browser",
    "just a moment",
    "additional verification required",
    "enable javascript and cookies to continue",
    "unusual traffic",
)
_CHALLENGE_CLASSES = frozenset({"g-recaptcha", "h-captcha", "cf-turnstile", "cf-challenge"})

# Indeed cards have no structured experience field, so look for it in the text.
_EXPERIENCE_RE = re.compile(
    r"\bfreshers?\b"
    r"|\d+\s*(?:-|to)\s*\d+\s*(?:years?|yrs?)\b"
    r"|\d+\s*\+?\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)
_WORK_MODE_PREFIX_RE = re.compile(r"^(remote|hybrid)(?:\s+work)?\s+in\s+(.+)$", re.IGNORECASE)
_EXTRA_LOCATIONS_RE = re.compile(r"\s*\+\s*\d+\s+locations?\b", re.IGNORECASE)

# --------------------------------------------------------------------------
# A tiny, forgiving element tree
# --------------------------------------------------------------------------
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt",
    "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li", "ol", "p", "section",
    "table", "td", "th", "tr", "ul",
})
_HIDDEN_TEXT_TAGS = frozenset({"script", "style"})


class _Node:
    """One HTML element: tag, attributes and children (elements or text)."""

    __slots__ = ("tag", "attrs", "children", "classes")

    def __init__(self, tag: str, attrs: Dict[str, str]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: List[Any] = []
        self.classes: FrozenSet[str] = frozenset(attrs.get("class", "").lower().split())

    def descendants(self) -> Iterator["_Node"]:
        """All elements below this one, in document order."""
        for child in self.children:
            if isinstance(child, _Node):
                yield child
                yield from child.descendants()

    def text(self) -> str:
        """Visible text, whitespace collapsed; block elements act as separators."""
        parts: List[str] = []
        self._collect_text(parts)
        return " ".join("".join(parts).split())

    def _collect_text(self, parts: List[str]) -> None:
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
                continue
            is_block = child.tag in _BLOCK_TAGS
            if is_block:
                parts.append(" ")
            child._collect_text(parts)
            if is_block:
                parts.append(" ")


class _TreeBuilder(HTMLParser):
    """Builds the tree. Stray end tags are ignored; an end tag closes any
    unclosed elements inside it, the way a browser would."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#document", {})
        self._stack: List[_Node] = [self.root]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        node = self._add(tag, attrs)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        self._add(tag, attrs)  # <br/>, <path .../>: never has children

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._stack[-1].tag not in _HIDDEN_TEXT_TAGS:
            self._stack[-1].children.append(data)

    def _add(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> _Node:
        node = _Node(tag, {name: value or "" for name, value in attrs})
        self._stack[-1].children.append(node)
        return node


def _parse_html(content: str) -> _Node:
    builder = _TreeBuilder()
    builder.feed(content)
    builder.close()
    return builder.root


# --------------------------------------------------------------------------
# Field readers
# --------------------------------------------------------------------------
def _matches(node: _Node, attribute: str, value: str) -> bool:
    if attribute == "class":
        return value in node.classes
    return node.attrs.get(attribute, "").lower() == value


def _find_text(scope: _Node, selectors: Tuple[Tuple[str, str], ...]) -> Optional[str]:
    """Text of the first non-empty element matching the highest-priority selector."""
    for attribute, value in selectors:
        for node in scope.descendants():
            if _matches(node, attribute, value):
                text = node.text()
                if text:
                    return text
    return None


def _find_title_link(card: _Node) -> Optional[_Node]:
    """The job's own title link: a.jcs-JobTitle, else the <a> inside h2.jobTitle."""
    for node in card.descendants():
        if node.tag == "a" and _TITLE_LINK_CLASS in node.classes:
            return node
    for node in card.descendants():
        if _TITLE_WRAPPER_CLASS in node.classes:
            for inner in node.descendants():
                if inner.tag == "a":
                    return inner
    return None


def _title_text(link: _Node) -> str:
    """Prefer Indeed's <span title="..."> inside the link, so a badge or label that
    shares the link cannot leak into the title; fall back to the link text."""
    for node in link.descendants():
        if node.tag == "span" and node.attrs.get("title"):
            return " ".join(node.attrs["title"].split())
    return link.text()


def _read_experience(
    card: _Node, title: str, snippet: Optional[str]
) -> Optional[Tuple[int, int]]:
    """Explicit experience element if present, else 'Fresher' / 'N-M years' in the text."""
    explicit = _find_text(card, _SELECTORS["experience"])
    if explicit:
        return normalize_experience(explicit)
    for text in (title, snippet or ""):
        text = text.replace("\u2013", "-").replace("\u2014", "-")  # en / em dash
        match = _EXPERIENCE_RE.search(text)
        if match:
            return normalize_experience(match.group(0))
    return None


def _read_salary(card: _Node) -> Optional[str]:
    salary = normalize_salary(_find_text(card, _SELECTORS["salary"]))
    return salary["normalized"] if salary else None


def _read_location(card: _Node) -> Optional[str]:
    raw = _find_text(card, _SELECTORS["location"])
    if not raw:
        return None
    raw = _EXTRA_LOCATIONS_RE.sub("", raw).strip()  # "Pune, Maharashtra +1 location"
    match = _WORK_MODE_PREFIX_RE.match(raw)
    if match:  # "Hybrid work in Pune, Maharashtra" -> "Pune, Maharashtra Hybrid"
        raw = f"{match.group(2)} {match.group(1)}"
    return normalize_location(raw)


# --------------------------------------------------------------------------
# Page-level checks (only used when no job cards were found)
# --------------------------------------------------------------------------
def _is_empty_results(root: _Node) -> bool:
    if any(_EMPTY_RESULTS_CLASS in node.classes for node in root.descendants()):
        return True
    return _EMPTY_RESULTS_TEXT in root.text().lower()


def _looks_blocked(root: _Node) -> bool:
    """True for Cloudflare / CAPTCHA challenge pages and login walls.

    Only visible text is searched, so a "captcha" mentioned inside a <script>
    does not count."""
    text = root.text().lower()
    if any(phrase in text for phrase in _CHALLENGE_PHRASES):
        return True
    return any(
        node.classes & _CHALLENGE_CLASSES
        or (node.tag == "input" and node.attrs.get("type", "").lower() == "password")
        for node in root.descendants()
    )


# --------------------------------------------------------------------------
# The scraper
# --------------------------------------------------------------------------
class IndeedInScraper(BaseScraper):
    """BaseScraper for the public Indeed India search-results page."""

    def __init__(
        self,
        source_id: str = SOURCE_NAME,
        base_url: str = DEFAULT_BASE_URL,
        snapshot_dir: str = "snapshots",
    ) -> None:
        super().__init__(source_id=source_id, base_url=base_url, snapshot_dir=snapshot_dir)

    def fetch(self, url: str) -> str:
        """GET the public page; 429, 403 and timeouts map onto BaseScraper's exceptions."""
        req = request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "en-IN,en;q=0.9",
            },
        )
        try:
            with request.urlopen(req, timeout=TIMEOUT_SECONDS) as response:
                body = response.read(MAX_RESPONSE_BYTES)
                charset = response.headers.get_content_charset() or "utf-8"
        except error.HTTPError as exc:
            raise self._http_error(url, exc.code) from exc
        except (socket.timeout, TimeoutError) as exc:  # distinct classes before Python 3.10
            raise NetworkTimeoutError(f"Timed out fetching {url}") from exc
        except error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise NetworkTimeoutError(f"Timed out fetching {url}") from exc
            raise ScraperException(f"Could not fetch {url}: {exc.reason}") from exc

        try:
            return body.decode(charset, errors="replace")
        except LookupError:  # server announced a charset Python does not know
            return body.decode("utf-8", errors="replace")

    @staticmethod
    def _http_error(url: str, status: int) -> ScraperException:
        if status == 429:
            return RateLimitedError(f"HTTP 429 (rate limited) from Indeed India for {url}")
        if status == 403:
            return AccessDeniedError(f"HTTP 403 (forbidden) from Indeed India for {url}")
        return ScraperException(f"HTTP {status} from Indeed India for {url}")

    def parse(self, content: str) -> List[Dict[str, Any]]:
        """Return one record per valid job card, or raise if this is not a results page.

        [] only for a genuine "no jobs matched" page. A challenge or login page
        raises AccessDeniedError. Anything else unrecognisable raises
        SelectorNotFoundError, which makes BaseScraper.run() save a snapshot.
        """
        root = _parse_html(content or "")
        cards = [node for node in root.descendants() if _CARD_CLASS in node.classes]

        if not cards:
            if _is_empty_results(root):
                return []
            if _looks_blocked(root):
                raise AccessDeniedError(
                    "Indeed India served a challenge or login page; not attempting to bypass it."
                )
            raise SelectorNotFoundError(
                f"No .{_CARD_CLASS} job cards found; Indeed's markup may have changed."
            )

        records = self._extract_records(cards)
        if not records:
            raise SelectorNotFoundError(
                f"Found {len(cards)} job cards but none had a title, company and job link; "
                "the selectors may have drifted."
            )
        return records

    def _extract_records(self, cards: List[_Node]) -> List[Dict[str, Any]]:
        records: List[Dict[str, Any]] = []
        seen_urls = set()
        for card in cards:
            record = self._read_card(card)
            if record is None or record["source_url"] in seen_urls:
                continue
            seen_urls.add(record["source_url"])
            records.append(record)

        skipped = len(cards) - len(records)
        if skipped:
            logger.warning(
                "Indeed India: skipped %d of %d cards (incomplete or duplicate).",
                skipped,
                len(cards),
            )
        return records

    def _read_card(self, card: _Node) -> Optional[Dict[str, Any]]:
        """One card -> one record, or None when title, company or job link is missing."""
        link = _find_title_link(card)
        title = _title_text(link) if link else ""
        organization = _find_text(card, _SELECTORS["organization"])
        source_url = self._job_url(link, card) if link else None
        if not (title and organization and source_url):
            logger.debug(
                "Skipping incomplete card (title=%r, organization=%r, url=%r).",
                title,
                organization,
                source_url,
            )
            return None

        snippet = _find_text(card, _SELECTORS["snippet"])
        experience_min, experience_max = _read_experience(card, title, snippet) or (None, None)
        return {
            "organization_name": organization,
            "title": title,
            "description": snippet,
            "experience_min": experience_min,
            "experience_max": experience_max,
            "salary_text": _read_salary(card),
            "location": _read_location(card),
            "source_url": source_url,
            "source_name": SOURCE_NAME,
        }

    def _job_url(self, link: _Node, card: _Node) -> Optional[str]:
        """Stable https://<host>/viewjob?jk=<key> when the job key is known.

        Only the title link is considered (never company or "Save" links), and the
        tracking parameters Indeed puts on /rc/clk links are dropped, so the same
        job always maps to the same URL."""
        href = link.attrs.get("href", "").strip()
        job_key = (
            link.attrs.get("data-jk")
            or card.attrs.get("data-jk")
            or (parse_qs(urlparse(href).query).get("jk") or [""])[0]
        )
        if job_key:
            return urljoin(self.base_url, f"/viewjob?jk={quote(job_key, safe='')}")
        if "/viewjob" in href or "/rc/clk" in href:
            url = urljoin(self.base_url, href)
            if urlparse(url).scheme in ("http", "https"):
                return url
        return None
        