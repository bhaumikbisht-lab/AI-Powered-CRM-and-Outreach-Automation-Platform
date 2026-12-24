"""
Offline unit tests for the Indeed India scraper (BE-74).

Nothing here touches the network or a database: HTML comes from the fixture or
from small inline snippets, urlopen is faked, and the DB connection is a mock.
"""

import io
import socket
import sys
from email.message import Message
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib import error

import pytest

# Make the repo root importable so a bare `pytest <file>` works as well as `python -m pytest`.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from automation.scrapers.base import (  # noqa: E402
    AccessDeniedError,
    BaseScraper,
    NetworkTimeoutError,
    RateLimitedError,
    ScraperException,
    SelectorNotFoundError,
)
from automation.scrapers.registry import (  # noqa: E402
    _SCRAPER_CLASS_MAP,
    is_source_approved,
    load_registry_from_db,
    run_scraper,
)
from automation.scrapers.sources.indeed_in import (  # noqa: E402
    DEFAULT_BASE_URL,
    SOURCE_NAME,
    TIMEOUT_SECONDS,
    IndeedInScraper,
)

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "indeed_in_sample.html"
URLOPEN = "automation.scrapers.sources.indeed_in.request.urlopen"
RUPEE = "\u20b9"  # written as an escape so the file survives any editor encoding

parse = IndeedInScraper().parse


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def load_fixture() -> str:
    return FIXTURE_PATH.read_text(encoding="utf-8")


def record(**fields):
    """An expected record: every field None except the ones given."""
    expected = {
        "organization_name": None,
        "title": None,
        "description": None,
        "experience_min": None,
        "experience_max": None,
        "salary_text": None,
        "location": None,
        "source_url": None,
        "source_name": "indeed_in",
    }
    expected.update(fields)
    return expected


def card(title="Trainee Engineer", org="Acme", jk="k1", href=None, extra=""):
    """One minimal, valid job card. `extra` is appended inside the card."""
    href = href or f"/rc/clk?jk={jk}"
    return (
        '<div class="job_seen_beacon"><h2 class="jobTitle">'
        f'<a class="jcs-JobTitle" data-jk="{jk}" href="{href}"><span>{title}</span></a></h2>'
        f'<span data-testid="company-name">{org}</span>{extra}</div>'
    )


class FakeResponse:
    """Just enough of what urlopen() returns."""

    def __init__(self, body: bytes, charset: str = "utf-8"):
        self._body = body
        self.headers = Message()
        self.headers["Content-Type"] = f"text/html; charset={charset}"

    def read(self, amount=None):
        return self._body if amount is None else self._body[:amount]

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def http_error(status: int) -> error.HTTPError:
    return error.HTTPError(DEFAULT_BASE_URL, status, "boom", Message(), io.BytesIO(b""))


def fake_connection(*rows):
    """Mock psycopg connection whose cursor returns the given sources rows."""
    cursor = MagicMock()
    cursor.fetchall.return_value = list(rows)
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    return connection


HEALTHY_ROW = (SOURCE_NAME, "Indeed India", DEFAULT_BASE_URL, True, "healthy")

EXPECTED_RECORDS = [
    record(
        organization_name="KiteStack Technologies",
        title="Junior Python Developer",
        description=(
            "Build FastAPI REST endpoints and parameterised PostgreSQL queries. "
            "0-2 years of experience with Python and SQL."
        ),
        experience_min=0,
        experience_max=2,
        salary_text=f"{RUPEE}5,00,000 - {RUPEE}8,00,000 a year",
        location="Bengaluru, Karnataka",
        source_url="https://in.indeed.com/viewjob?jk=ind1001",
    ),
    record(
        organization_name="FinPulse India",
        title="Frontend Engineering Intern (Freshers)",
        description="Work on React 18 dashboards and accessible UI components.",
        experience_min=0,
        experience_max=0,
        salary_text=f"{RUPEE}25,000 a month",
        location="Mumbai, Maharashtra (Remote)",
        source_url="https://in.indeed.com/viewjob?jk=ind1002",
    ),
    record(
        organization_name="RiverData Analytics",
        title="Associate Data Analyst",
        description=(
            "Minimum 1 year of experience in SQL reporting. "
            "Python ETL scripts and operational dashboards."
        ),
        experience_min=1,
        experience_max=1,
        location="Hyderabad, Telangana (Hybrid)",
        source_url="https://in.indeed.com/viewjob?jk=ind1003",
    ),
    record(
        organization_name="Nirmal Cloud Pvt Ltd",
        title="Graduate Software Trainee",
        source_url="https://in.indeed.com/rc/clk?fccid=9f8e7d&vjs=3",
    ),
]


# --------------------------------------------------------------------------
# The offline fixture
# --------------------------------------------------------------------------
class TestFixtureParsing:
    def test_returns_exactly_the_expected_records(self):
        assert parse(load_fixture()) == EXPECTED_RECORDS

    def test_skips_incomplete_cards_and_dedupes_repeats(self):
        records = parse(load_fixture())
        urls = [r["source_url"] for r in records]
        assert len(urls) == len(set(urls)) == 4  # sponsored repeat of job 1 is dropped
        assert not any("ind1007" in url for url in urls)  # card without a company name
        assert "Management Trainee" not in [r["title"] for r in records]  # card without a job link


# --------------------------------------------------------------------------
# Field rules (small inline pages)
# --------------------------------------------------------------------------
class TestSourceUrl:
    def test_only_the_title_link_can_be_the_source_url(self):
        company_link_only = (
            '<div class="job_seen_beacon"><h2 class="jobTitle"><span>Trainee</span></h2>'
            '<span data-testid="company-name"><a href="/cmp/Foo-Inc">Foo Inc</a></span>'
            '<a href="#">Save job</a></div>'
        )
        records = parse(company_link_only + card(title="Valid Role", jk="ok1"))
        assert [r["title"] for r in records] == ["Valid Role"]

    def test_tracking_parameters_are_dropped_when_the_job_key_is_known(self):
        href = "https://in.indeed.com/rc/clk?jk=abc123&amp;bb=TRACK&amp;xkcb=1"
        [rec] = parse(card(jk="", href=href))  # no data-jk: key comes from the href
        assert rec["source_url"] == "https://in.indeed.com/viewjob?jk=abc123"

    def test_job_key_on_the_card_itself_is_used(self):
        html = card(jk="", href="/viewjob").replace(
            '<div class="job_seen_beacon">', '<div class="job_seen_beacon" data-jk="cardkey">', 1
        )
        [rec] = parse(html)
        assert rec["source_url"] == "https://in.indeed.com/viewjob?jk=cardkey"

    def test_job_key_is_url_quoted(self):
        [rec] = parse(card(jk="x&amp;evil=1"))
        assert rec["source_url"] == "https://in.indeed.com/viewjob?jk=x%26evil%3D1"

    def test_host_follows_the_base_url_from_the_database(self):
        scraper = IndeedInScraper(base_url="https://www.indeed.co.in/jobs?q=intern")
        [rec] = scraper.parse(card(jk="z9"))
        assert rec["source_url"] == "https://www.indeed.co.in/viewjob?jk=z9"

    def test_non_http_links_are_rejected(self):
        evil = card(title="Evil", jk="", href="javascript:void('/viewjob')")
        records = parse(evil + card(title="Fine", jk="ok2"))
        assert [r["title"] for r in records] == ["Fine"]


class TestTitle:
    def test_title_link_inside_the_title_heading_is_enough(self):
        html = (
            '<div class="job_seen_beacon"><h2 class="jobTitle">'
            '<a href="/rc/clk?jk=alt1"><span>Alt Markup Role</span></a></h2>'
            '<span data-testid="company-name">Acme</span></div>'
        )
        [rec] = parse(html)
        assert rec["title"] == "Alt Markup Role"
        assert rec["source_url"] == "https://in.indeed.com/viewjob?jk=alt1"

    def test_a_job_looking_link_outside_the_title_is_not_a_title(self):
        no_title_link = (
            '<div class="job_seen_beacon"><span data-testid="company-name">Foo</span>'
            '<a href="/rc/clk?jk=zzz">Apply now</a></div>'
        )
        records = parse(no_title_link + card(title="Valid Role", jk="ok1"))
        assert [r["title"] for r in records] == ["Valid Role"]

    def test_badge_inside_the_title_link_is_not_part_of_the_title(self):
        html = (
            '<div class="job_seen_beacon"><h2 class="jobTitle">'
            '<a class="jcs-JobTitle" data-jk="b1" href="/rc/clk?jk=b1">'
            '<span class="badge">new</span><span title="Real Title">Real Title</span></a></h2>'
            '<span data-testid="company-name">Acme</span></div>'
        )
        [rec] = parse(html)
        assert rec["title"] == "Real Title"


class TestSalary:
    def test_generic_metadata_chips_are_not_salary(self):
        chips = '<ul><li><div data-testid="attribute_snippet_testid">8 hour shift</div></li></ul>'
        [rec] = parse(card(extra=chips))
        assert rec["salary_text"] is None

    def test_salary_without_digits_is_dropped(self):
        [rec] = parse(card(extra='<div class="salary-snippet-container">Not disclosed</div>'))
        assert rec["salary_text"] is None


class TestExperience:
    @pytest.mark.parametrize(
        "snippet, expected",
        [
            ("0-2 years of experience", (0, 2)),
            ("3 to 5 yrs experience", (3, 5)),
            ("0\u20132 years", (0, 2)),  # en dash
            ("Minimum 1+ year of experience", (1, 1)),
            ("Build React 18 dashboards for 200 clients", (None, None)),
            ("Join us for 6 months", (None, None)),
        ],
    )
    def test_read_from_the_snippet(self, snippet, expected):
        [rec] = parse(card(extra=f'<div class="job-snippet">{snippet}</div>'))
        assert (rec["experience_min"], rec["experience_max"]) == expected

    def test_fresher_in_the_title(self):
        [rec] = parse(card(title="Fresher Java Developer"))
        assert (rec["experience_min"], rec["experience_max"]) == (0, 0)

    def test_explicit_experience_element_wins(self):
        extra = '<div class="experience-snippet">3-5 years</div><div class="job-snippet">1 year</div>'
        [rec] = parse(card(extra=extra))
        assert (rec["experience_min"], rec["experience_max"]) == (3, 5)


class TestLocation:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("Pune, Maharashtra", "Pune, Maharashtra"),
            ("Remote in Pune, Maharashtra", "Pune, Maharashtra (Remote)"),
            ("Hybrid work in Pune, Maharashtra", "Pune, Maharashtra (Hybrid)"),
            ("Pune, Maharashtra +2 locations", "Pune, Maharashtra"),
            ("Remote", "Remote"),
            ("Work from home", "Remote"),
        ],
    )
    def test_cleaned_for_the_normalizer(self, raw, expected):
        [rec] = parse(card(extra=f'<div data-testid="text-location">{raw}</div>'))
        assert rec["location"] == expected


class TestHtmlRobustness:
    def test_entities_are_decoded(self):
        [rec] = parse(card(org="Acme &amp; Co"))
        assert rec["organization_name"] == "Acme & Co"

    def test_line_breaks_separate_words(self):
        [rec] = parse(card(extra='<div class="job-snippet">First line<br/>Second line</div>'))
        assert rec["description"] == "First line Second line"

    def test_script_text_never_leaks_into_fields(self):
        extra = '<div class="job-snippet">Real text<script>var x = "captcha";</script></div>'
        [rec] = parse(card(extra=extra))
        assert rec["description"] == "Real text"

    def test_unclosed_tag_does_not_swallow_later_cards(self):
        sloppy = card(title="Job 2", jk="k2", extra="<p>unclosed paragraph")
        rich = card(
            title="Job 3",
            jk="k3",
            extra='<div data-testid="text-location">Pune, Maharashtra</div>'
            '<div class="job-snippet">1 year</div>',
        )
        records = parse(card(title="Job 1", jk="k1") + sloppy + rich)
        assert [r["title"] for r in records] == ["Job 1", "Job 2", "Job 3"]
        # nothing bleeds from the next card into the sloppy one
        assert records[1]["location"] is None
        assert records[1]["description"] is None
        assert records[2]["location"] == "Pune, Maharashtra"

    def test_stray_end_tags_are_ignored(self):
        records = parse(card(extra="</span></p></div></div>") + card(title="Next", jk="k2"))
        assert [r["title"] for r in records] == ["Trainee Engineer", "Next"]


# --------------------------------------------------------------------------
# Page-level outcomes
# --------------------------------------------------------------------------
class TestPageOutcomes:
    @pytest.mark.parametrize("html", ["", "   \n"])
    def test_blank_document_is_an_error_not_an_empty_result(self, html):
        with pytest.raises(SelectorNotFoundError):
            parse(html)

    @pytest.mark.parametrize(
        "html",
        [
            '<div class="jobsearch-NoResult-messageContainer">Nothing here</div>',
            "<html><body><p>The search <b>xyz</b> did not match any jobs.</p></body></html>",
        ],
    )
    def test_genuine_no_results_page_returns_an_empty_list(self, html):
        assert parse(html) == []

    @pytest.mark.parametrize(
        "html",
        [
            "<html><head><title>Just a moment...</title></head><body>Verify you are human</body></html>",
            "<body><h1>Sign in</h1><form><input type='password' name='pw'></form></body>",
            '<body><div class="cf-turnstile"></div></body>',
        ],
    )
    def test_challenge_and_login_pages_raise_access_denied(self, html):
        with pytest.raises(AccessDeniedError):
            parse(html)

    def test_challenge_wording_inside_a_script_is_not_a_challenge(self):
        html = '<body><p>New layout</p><script>var t = "Verify you are human";</script></body>'
        with pytest.raises(SelectorNotFoundError):
            parse(html)

    def test_unrecognised_layout_raises_selector_not_found(self):
        with pytest.raises(SelectorNotFoundError):
            parse("<html><body><div class='results'><p>New layout</p></div></body></html>")

    def test_cards_found_but_none_valid_raises_selector_not_found(self):
        no_link = (
            '<div class="job_seen_beacon"><h2 class="jobTitle"><span>T</span></h2>'
            '<span data-testid="company-name">C</span></div>'
        )
        with pytest.raises(SelectorNotFoundError):
            parse(no_link * 2)


# --------------------------------------------------------------------------
# fetch(): HTTP outcomes -> BaseScraper exceptions
# --------------------------------------------------------------------------
class TestFetch:
    def test_success_decodes_the_body_and_sends_an_identifying_user_agent(self):
        body = f"Fresher {RUPEE}25,000".encode("utf-8")
        with patch(URLOPEN, return_value=FakeResponse(body)) as urlopen:
            text = IndeedInScraper().fetch(DEFAULT_BASE_URL)
        assert text == f"Fresher {RUPEE}25,000"
        request_sent = urlopen.call_args.args[0]
        assert request_sent.full_url == DEFAULT_BASE_URL
        assert "PublicListingsBot" in request_sent.get_header("User-agent")
        assert urlopen.call_args.kwargs["timeout"] == TIMEOUT_SECONDS

    def test_unknown_charset_falls_back_to_utf8(self):
        with patch(URLOPEN, return_value=FakeResponse(b"ok", charset="no-such-charset")):
            assert IndeedInScraper().fetch(DEFAULT_BASE_URL) == "ok"

    @pytest.mark.parametrize(
        "status, expected",
        [
            (429, RateLimitedError),
            (403, AccessDeniedError),
            (500, ScraperException),
            (404, ScraperException),
        ],
    )
    def test_http_status_maps_to_the_matching_exception(self, status, expected):
        with patch(URLOPEN, side_effect=http_error(status)):
            with pytest.raises(ScraperException) as excinfo:
                IndeedInScraper().fetch(DEFAULT_BASE_URL)
        assert type(excinfo.value) is expected

    @pytest.mark.parametrize(
        "failure",
        [
            TimeoutError("slow"),
            socket.timeout("slow"),
            error.URLError(socket.timeout("slow")),
        ],
    )
    def test_timeouts_map_to_network_timeout_error(self, failure):
        with patch(URLOPEN, side_effect=failure):
            with pytest.raises(NetworkTimeoutError):
                IndeedInScraper().fetch(DEFAULT_BASE_URL)

    def test_other_connection_failures_map_to_a_plain_scraper_exception(self):
        with patch(URLOPEN, side_effect=error.URLError("name resolution failed")):
            with pytest.raises(ScraperException) as excinfo:
                IndeedInScraper().fetch(DEFAULT_BASE_URL)
        assert type(excinfo.value) is ScraperException


# --------------------------------------------------------------------------
# End to end through BaseScraper.run()
# --------------------------------------------------------------------------
@pytest.fixture
def scraper(tmp_path):
    instance = IndeedInScraper(snapshot_dir=str(tmp_path))
    with patch.object(instance, "human_delay", return_value=None):
        yield instance


class TestRunThroughBaseScraper:
    def test_happy_path_fetch_and_parse(self, scraper):
        response = FakeResponse(load_fixture().encode("utf-8"))
        with patch(URLOPEN, return_value=response):
            assert scraper.run() == EXPECTED_RECORDS

    def test_layout_change_saves_a_capped_snapshot_and_returns_empty(self, scraper, tmp_path):
        page = "<html><body><div>New layout</div></body></html>" + "x" * 80_000
        with patch.object(scraper, "fetch", return_value=page):
            assert scraper.run() == []
        snapshot = tmp_path / "indeed_in_selector_failure.html"
        assert snapshot.exists()
        assert snapshot.stat().st_size <= 50 * 1024

    def test_challenge_page_returns_empty_and_saves_no_snapshot(self, scraper, tmp_path):
        with patch.object(scraper, "fetch", return_value="<title>Just a moment...</title>"):
            assert scraper.run() == []
        assert list(tmp_path.iterdir()) == []

    def test_http_429_halts_the_scraper_after_one_request(self, scraper):
        with patch(URLOPEN, side_effect=http_error(429)) as urlopen:
            assert scraper.run() == []
            assert scraper.run() == []
        assert scraper.is_rate_limited is True
        assert urlopen.call_count == 1

    def test_http_403_returns_empty_without_halting(self, scraper):
        with patch(URLOPEN, side_effect=http_error(403)):
            assert scraper.run() == []
        assert scraper.is_rate_limited is False


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------
class TestRegistry:
    def test_source_is_approved_and_registered(self):
        assert is_source_approved(SOURCE_NAME)
        assert _SCRAPER_CLASS_MAP[SOURCE_NAME] is IndeedInScraper
        assert issubclass(IndeedInScraper, BaseScraper)

    def test_live_registry_lists_the_source_when_enabled_and_healthy(self):
        live = load_registry_from_db(fake_connection(HEALTHY_ROW))
        assert live[SOURCE_NAME]["scraper_cls"] is IndeedInScraper
        assert live[SOURCE_NAME]["base_url"] == DEFAULT_BASE_URL

    def test_run_scraper_builds_the_scraper_from_the_db_row_and_runs_it(self):
        with patch.object(IndeedInScraper, "human_delay", return_value=None), \
                patch.object(IndeedInScraper, "fetch", return_value=load_fixture()):
            records = run_scraper(SOURCE_NAME, conn=fake_connection(HEALTHY_ROW))
        assert records == EXPECTED_RECORDS
        