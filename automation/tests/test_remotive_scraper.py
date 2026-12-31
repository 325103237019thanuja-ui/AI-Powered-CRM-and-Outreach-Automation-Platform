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
from backend.app.api.v1.webhooks import RawScraperItem  # noqa: E402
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
    expected_fields = {
        "source_identifier",
        "source_url",
        "company_name",
        "title",
        "description",
        "opportunity_type",
        "experience_text",
        "salary_text",
        "location",
    }
    assert all(set(job) == expected_fields for job in jobs)
    for job in jobs:
        RawScraperItem.model_validate(job)


def test_organization_name(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert jobs[0]["company_name"] == "Northstar Labs"
    assert jobs[1]["company_name"] == "BrightHelp"


def test_job_title(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert jobs[0]["title"] == "Python Developer"
    assert jobs[1]["title"] == "Support Specialist"


def test_job_description(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert "maintainable Python APIs" in jobs[0]["description"]
    assert "resolve product questions" in jobs[1]["description"]


def test_experience_text_matches_ingest_contract(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert jobs[0]["experience_text"] == "2-4 years experience"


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
    assert job["experience_text"] is None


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
    assert job["experience_text"] == "3-5 years experience"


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


def test_description_skips_empty_matching_nodes(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/fallback-description-3004">
        Backend Engineer • Example Systems
      </a></h2>
      <div class="description"></div>
      <div itemprop="description">
        Build and maintain reliable backend services for distributed teams.
      </div>
    </article>
    """
    job = scraper.parse(html)[0]
    assert job["description"] == (
        "Build and maintain reliable backend services for distributed teams."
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
    assert support["experience_text"] is None
    assert ui_designer["description"] is None
    assert ui_designer["salary_text"] is None


def test_listing_without_required_company_is_skipped(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/anonymous-role-3005">
        Anonymous Role
      </a></h2>
    </article>
    """
    assert scraper.parse(html) == []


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


def test_scraper_output_matches_raw_scraper_item_contract(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    parsed_items = [RawScraperItem.model_validate(job) for job in jobs]
    assert all(item.opportunity_type == "job" for item in parsed_items)
    assert all(item.company_name and item.title for item in parsed_items)
    assert all(item.source_identifier and len(item.source_identifier) <= 255
               for item in parsed_items)


def test_raw_scraper_item_requires_source_identifier(scraper, sample_html):
    job = scraper.parse(sample_html)[0]
    job.pop("source_identifier")
    with pytest.raises(ValueError, match="source_identifier"):
        RawScraperItem.model_validate(job)


def test_description_falls_back_to_later_nonempty_element(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/platform-engineer-3004">
        Platform Engineer • Example Systems
      </a></h2>
      <div class="description"></div>
      <p class="job-description">
        Build reliable platform services for distributed engineering teams.
      </p>
    </article>
    """
    assert scraper.parse(html)[0]["description"] == (
        "Build reliable platform services for distributed engineering teams."
    )


def test_source_identifier_is_derived_from_job_url(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    assert jobs[0]["source_identifier"] == "python-developer-1001"
    assert all(job["opportunity_type"] == "job" for job in jobs)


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
    assert jobs[0]["company_name"] == "Example Co"


def test_empty_html_returns_empty_list(scraper):
    assert scraper.parse("") == []
    assert scraper.parse("   \n ") == []


def test_duplicate_source_url_is_removed(scraper, sample_html):
    jobs = scraper.parse(sample_html)
    urls = [job["source_url"] for job in jobs]
    assert len(urls) == len(set(urls))


def test_tracking_parameters_fragments_and_www_host_are_canonicalized(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="https://www.remotive.com/remote-jobs/engineering/role-9001?utm_source=feed&utm_medium=email&utm_campaign=launch&gclid=tracking&board=remote#apply">
        Systems Engineer • Example Systems
      </a></h2>
    </article>
    <article class="job-listing">
      <h2><a href="https://remotive.com/remote-jobs/engineering/role-9001?board=remote&fbclid=tracking#details">
        Systems Engineer • Example Systems
      </a></h2>
    </article>
    """
    jobs = scraper.parse(html)
    assert len(jobs) == 1
    assert jobs[0]["source_url"] == (
        "https://remotive.com/remote-jobs/engineering/role-9001?board=remote"
    )


def test_tracking_parameters_and_fragments_are_canonicalized(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/platform-engineer-3005?utm_source=newsletter#apply">
        Platform Engineer • Example Systems
      </a></h2>
      <p class="description">
        Build and maintain reliable platform services for distributed teams.
      </p>
    </article>
    <article class="job-listing">
      <h2><a href="https://www.remotive.com/remote-jobs/engineering/platform-engineer-3005?fbclid=tracking">
        Platform Engineer • Example Systems
      </a></h2>
      <p class="description">
        Build and maintain reliable platform services for distributed teams.
      </p>
    </article>
    """
    jobs = scraper.parse(html)
    assert len(jobs) == 1
    assert jobs[0]["source_url"] == (
        "https://remotive.com/remote-jobs/engineering/platform-engineer-3005"
    )


@pytest.mark.parametrize(
    ("first_url", "second_url"),
    [
        (
            "http://remotive.com/remote-jobs/engineering/role-9001",
            "https://remotive.com/remote-jobs/engineering/role-9001",
        ),
        (
            "https://remotive.com/remote-jobs/engineering/role-9001/",
            "https://remotive.com/remote-jobs/engineering/role-9001",
        ),
        (
            "https://www.remotive.com/remote-jobs/engineering/role-9001",
            "https://remotive.com/remote-jobs/engineering/role-9001",
        ),
        (
            "https://remotive.com/remote-jobs/engineering/role-9001?utm_source=feed",
            "https://remotive.com/remote-jobs/engineering/role-9001",
        ),
        (
            "HTTP://WWW.REMOTIVE.COM/remote-jobs/engineering/role-9001/",
            "https://remotive.com/remote-jobs/engineering/role-9001",
        ),
    ],
    ids=[
        "http-and-https",
        "trailing-slash",
        "www-hostname",
        "tracking-query",
        "combined-scheme-slash-www-and-host-case",
    ],
)
def test_equivalent_urls_are_canonicalized_before_deduplication(
    scraper, first_url, second_url
):
    html = f"""
    <article class="job-listing">
      <h2><a href="{first_url}">
        Systems Engineer • Example Systems
      </a></h2>
    </article>
    <article class="job-listing">
      <h2><a href="{second_url}">
        Systems Engineer • Example Systems
      </a></h2>
    </article>
    """
    jobs = scraper.parse(html)
    assert len(jobs) == 1
    assert jobs[0]["source_url"] == (
        "https://remotive.com/remote-jobs/engineering/role-9001"
    )
    assert jobs[0]["source_identifier"] == "role-9001"


def test_distinct_job_urls_are_not_deduplicated(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/role-9001?board=remote">
        Systems Engineer • Example Systems
      </a></h2>
    </article>
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/role-9002?board=remote">
        Senior Systems Engineer • Example Systems
      </a></h2>
    </article>
    """
    jobs = scraper.parse(html)
    assert len(jobs) == 2
    assert jobs[0]["source_identifier"] != jobs[1]["source_identifier"]


def test_distinct_nontracking_query_values_are_preserved(scraper):
    html = """
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/role-9001?listing_id=one">
        Systems Engineer • Example Systems
      </a></h2>
    </article>
    <article class="job-listing">
      <h2><a href="/remote-jobs/engineering/role-9001?listing_id=two">
        Systems Engineer • Example Systems
      </a></h2>
    </article>
    """
    jobs = scraper.parse(html)
    assert len(jobs) == 2
    assert len({job["source_identifier"] for job in jobs}) == 2
    assert {job["source_url"] for job in jobs} == {
        "https://remotive.com/remote-jobs/engineering/role-9001?listing_id=one",
        "https://remotive.com/remote-jobs/engineering/role-9001?listing_id=two",
    }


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
