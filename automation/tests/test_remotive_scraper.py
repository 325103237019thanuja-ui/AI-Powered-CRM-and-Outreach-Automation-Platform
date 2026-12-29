"""Offline unit tests for the BE-79 Remotive scraper."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from automation.scrapers.base import (  # noqa: E402
    AccessDeniedError,
    BaseScraper,
    NetworkTimeoutError,
    RateLimitedError,
    ScraperException,
)
from automation.scrapers.registry import (  # noqa: E402
    _SCRAPER_CLASS_MAP,
    is_source_approved,
    register_scraper,
)
from automation.scrapers.sources.remotive import (  # noqa: E402
    RemotiveScraper,
    _DOMParser,
)


FIXTURE = Path(__file__).parent / "fixtures" / "remotive_sample.html"


@pytest.fixture()
def scraper():
    return RemotiveScraper()


@pytest.fixture()
def sample_html():
    return FIXTURE.read_text(encoding="utf-8")


def test_successful_job_extraction(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert len(jobs) == 3
    assert all(set(job) == {
        "organization_name",
        "title",
        "description",
        "experience_min",
        "experience_max",
        "salary_text",
        "location",
        "source_url",
        "source_name",
    } for job in jobs)


def test_organization_name(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert jobs[0]["organization_name"] == "Northstar Labs"
    assert jobs[1]["organization_name"] == "BrightHelp"


def test_job_title(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert jobs[0]["title"] == "Python Developer"
    assert jobs[1]["title"] == "Support Specialist"


def test_job_description(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert "maintainable Python APIs" in jobs[0]["description"]
    assert "resolve product questions" in jobs[1]["description"]


def test_experience_minimum_and_maximum(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert jobs[0]["experience_min"] == 2
    assert jobs[0]["experience_max"] == 4


def test_salary_without_experience_does_not_infer_experience(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/systems-engineer-3001">
        Systems Engineer • Example Systems
      </a></h2>
      <p class="description">
        Build and support distributed systems remotely.
      </p>
      <span class="salary">$70k - $95k / year</span>
    </article>
    """
    job = scraper.parse(html)[0]
    assert job["experience_min"] is None
    assert job["experience_max"] is None


def test_explicit_experience_range_is_extracted(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/systems-engineer-3002">
        Systems Engineer • Example Systems
      </a></h2>
      <p class="description">
        Build distributed systems. Requires 3-5 years of experience.
      </p>
    </article>
    """
    job = scraper.parse(html)[0]
    assert job["experience_min"] == 3
    assert job["experience_max"] == 5


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("3 years of experience", (3, 3)),
        ("Experience required: 2 years", (2, 2)),
        ("5+ years experience", (5, 5)),
    ],
)
def test_explicit_single_experience_values(scraper, text, expected):
    assert scraper._experience(text) == expected


@pytest.mark.parametrize("text", ["No experience required", "Fresher"])
def test_no_experience_and_fresher_are_zero_experience(scraper, text):
    assert scraper._experience(text) == (0, 0)


def test_conflicting_experience_values_are_ambiguous(scraper):
    assert scraper._experience(
        "Requires 2 years experience; also requires 5 years of experience."
    ) == (None, None)
    assert scraper._experience("2 or 3 years of experience") == (None, None)
    assert scraper._experience("Experience required: 2 or 3 years") == (
        None,
        None,
    )


def test_nested_description_text_preserves_document_order(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/platform-engineer-3003">
        Platform Engineer • Example Systems
      </a></h2>
      <p class="description">Build <strong>reliable</strong> APIs for
        <em>remote</em> teams using cloud tools.</p>
    </article>
    """
    job = scraper.parse(html)[0]
    assert job["description"] == (
        "Build reliable APIs for remote teams using cloud tools."
    )


@pytest.mark.parametrize(
    ("markup", "expected"),
    [
        ("Build <strong>secure</strong> APIs", "Build secure APIs"),
        ("Build<strong>secure</strong>APIs", "BuildsecureAPIs"),
        ("Work with <em>remote</em> teams", "Work with remote teams"),
    ],
)
def test_inline_markup_preserves_source_whitespace(markup, expected):
    parser = _DOMParser()
    parser.feed(markup)
    assert parser.root.text() == expected


def test_missing_optional_fields(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    support = jobs[1]
    ui_designer = jobs[2]
    assert support["salary_text"] is None
    assert support["experience_min"] is None
    assert ui_designer["description"] is None
    assert ui_designer["salary_text"] is None


def test_salary_information(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert jobs[0]["salary_text"] == "$70k - $95k / year"


def test_remote_location(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert all(job["location"] == "Remote" for job in jobs)


def test_source_url_is_absolute(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert jobs[0]["source_url"] == (
        "https://remotive.com/remote-jobs/software-development/"
        "python-developer-1001"
    )
    assert jobs[1]["source_url"].startswith("https://remotive.com/")


def test_source_name(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert all(job["source_name"] == "remotive" for job in jobs)


def test_missing_or_malformed_job_urls_are_ignored(scraper):
    html = """
    <article class="job-listing">
      <a>Listing with no href</a>
      <a href="javascript:/remote-jobs/engineering/unsafe">Unsafe URL</a>
      <a href="https://[::1/remote-jobs/engineering/malformed">
        Malformed URL
      </a>
      <a href="https://example.com/remote-jobs/engineering/external">
        External listing
      </a>
    </article>
    """
    assert scraper.parse(html) == []


def test_fetch_maps_timeout_to_scraper_exception(scraper):
    with patch(
        "automation.scrapers.sources.remotive.requests.get",
        side_effect=requests.Timeout("timed out"),
    ):
        with pytest.raises(NetworkTimeoutError):
            scraper.fetch(scraper.base_url)


def test_fetch_maps_connection_failure_to_scraper_exception(scraper):
    with patch(
        "automation.scrapers.sources.remotive.requests.get",
        side_effect=requests.ConnectionError("connection failed"),
    ):
        with pytest.raises(ScraperException, match="Remotive request failed"):
            scraper.fetch(scraper.base_url)


def test_fetch_maps_http_errors_to_scraper_exception(scraper):
    response = MagicMock(status_code=500)
    response.raise_for_status.side_effect = requests.HTTPError("server error")
    with patch(
        "automation.scrapers.sources.remotive.requests.get",
        return_value=response,
    ):
        with pytest.raises(ScraperException, match="HTTP 500"):
            scraper.fetch(scraper.base_url)


@pytest.mark.parametrize(
    ("status_code", "exception"),
    [(429, RateLimitedError), (403, AccessDeniedError)],
)
def test_fetch_maps_restricted_http_statuses(scraper, status_code, exception):
    response = MagicMock(status_code=status_code)
    with patch(
        "automation.scrapers.sources.remotive.requests.get",
        return_value=response,
    ):
        with pytest.raises(exception):
            scraper.fetch(scraper.base_url)


def test_malformed_html_is_handled(scraper):
    html = (
        "<article class='job-listing'><h2>"
        "<a href='/remote-jobs/engineering/qa-engineer-2001'>"
        "QA Engineer • Example Co<p>3-5 years experience"
    )
    jobs = scraper.parse(html)
    assert len(jobs) == 1
    assert jobs[0]["title"] == "QA Engineer"
    assert jobs[0]["organization_name"] == "Example Co"


def test_empty_html_returns_empty_list(scraper):
    assert scraper.parse("") == []
    assert scraper.parse("   \n ") == []


def test_duplicate_source_url_is_removed(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    urls = [job["source_url"] for job in jobs]
    assert len(urls) == len(set(urls))


def test_multiple_job_listings(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert len(jobs) == 3


def test_scraper_subclasses_base_scraper():
    assert issubclass(RemotiveScraper, BaseScraper)


def test_registry_registration():
    assert is_source_approved("remotive")
    assert _SCRAPER_CLASS_MAP["remotive"] is RemotiveScraper


def test_register_scraper_rejects_non_scraper_class():
    with pytest.raises(TypeError, match="subclass of BaseScraper"):
        register_scraper("remotive", MagicMock())
