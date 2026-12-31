"""
Unit and regression tests for automation/scrapers/sources/weworkremotely.py (BE-80).

Covers offline fixture parsing, RawScraperItem contract alignment, fresh-process
auto-registration, HTML void/unclosed/nested <li> handling, URL validation /
canonicalization / host checks / deduplication, salary & experience false
positives, 255-character field limits, and error handling.
"""

from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock, patch

import httpx
import pytest

from automation.scrapers.base import (
    AccessDeniedError,
    BaseScraper,
    NetworkTimeoutError,
    RateLimitedError,
    SelectorNotFoundError,
)
from automation.scrapers.registry import (
    _SCRAPER_CLASS_MAP,
    get_scraper_class,
    is_source_approved,
    load_registry_from_db,
)
from automation.scrapers.sources.weworkremotely import (
    DEFAULT_BASE_URL,
    MAX_FIELD_LEN,
    SOURCE_NAME,
    WeWorkRemotelyScraper,
    _build_source_identifier,
    _canonicalize_url,
    _parse_experience_fields,
    _parse_salary_text,
)
from backend.app.api.v1.webhooks import RawScraperItem

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "weworkremotely_sample.html"
REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _make_mock_conn(rows):
    """Returns a mock psycopg connection yielding the supplied source rows."""
    mock_cursor = MagicMock()
    mock_cursor.__enter__ = lambda s: s
    mock_cursor.__exit__ = MagicMock(return_value=False)
    mock_cursor.fetchall.return_value = rows

    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor
    return mock_conn


class TestWeWorkRemotelyParsing:
    def setup_method(self):
        self.scraper = WeWorkRemotelyScraper(
            source_id=SOURCE_NAME,
            base_url=DEFAULT_BASE_URL,
        )
        self.sample_html = FIXTURE_PATH.read_text(encoding="utf-8")

    def test_is_base_scraper_subclass(self):
        assert issubclass(WeWorkRemotelyScraper, BaseScraper)

    def test_parses_only_valid_listings(self):
        results = self.scraper.parse(self.sample_html)
        assert len(results) == 4

    def test_all_parsed_items_validate_against_raw_scraper_item(self):
        expected_keys = {
            "source_identifier",
            "source_url",
            "company_name",
            "title",
            "description",
            "opportunity_type",
            "experience_text",
            "salary_text",
            "location",
            "published_at",
        }
        results = self.scraper.parse(self.sample_html)
        for item in results:
            assert set(item.keys()) == expected_keys
            assert expected_keys.issubset(set(RawScraperItem.model_fields.keys()))
            validated = RawScraperItem.model_validate(item)
            assert validated.source_identifier
            assert validated.company_name
            assert validated.title
            assert validated.opportunity_type == "job"
            assert validated.source_url.startswith("https://weworkremotely.com/")

    def test_standard_listing_fields(self):
        results = self.scraper.parse(self.sample_html)
        first = results[0]

        assert first == {
            "source_identifier": "acme-cloud-junior-python-developer",
            "source_url": (
                "https://weworkremotely.com/remote-jobs/"
                "acme-cloud-junior-python-developer"
            ),
            "company_name": "Acme Cloud",
            "title": "Junior Python Developer",
            "description": (
                "Build FastAPI services and PostgreSQL pipelines. "
                "Requires 2-4 years of experience."
            ),
            "opportunity_type": "job",
            "experience_text": "2-4 years",
            "salary_text": "$80,000 - $110,000 USD",
            "location": "Remote",
            "published_at": None,
        }

    def test_fresher_experience_and_inline_salary(self):
        results = self.scraper.parse(self.sample_html)
        second = results[1]

        assert second["company_name"] == "Northstar Labs"
        assert second["title"] == "Associate QA Engineer"
        assert second["experience_text"] == "Fresher"
        assert second["salary_text"] == "$55k - $65k per year"
        assert second["location"] == "Remote"
        assert second["source_url"] == (
            "https://weworkremotely.com/remote-jobs/"
            "northstar-labs-associate-qa-engineer"
        )

    def test_missing_optional_fields_are_nullable(self):
        results = self.scraper.parse(self.sample_html)
        third = results[2]

        assert third["company_name"] == "Pixelcraft Studio"
        assert third["title"] == "Frontend Intern"
        assert third["description"] is None
        assert third["experience_text"] is None
        assert third["salary_text"] is None
        assert third["location"] == "Remote"

    def test_explicit_single_experience_and_unparseable_salary(self):
        results = self.scraper.parse(self.sample_html)
        fourth = results[3]

        assert fourth["company_name"] == "Vector Data"
        assert fourth["title"] == "Backend Engineer"
        assert fourth["experience_text"] == "3 years"
        assert fourth["salary_text"] is None
        assert fourth["location"] == "Remote"

    def test_missing_jobs_section_raises_selector_not_found(self):
        with pytest.raises(SelectorNotFoundError):
            self.scraper.parse("<html><body><p>Unexpected layout</p></body></html>")

    def test_empty_html_raises_selector_not_found(self):
        with pytest.raises(SelectorNotFoundError):
            self.scraper.parse("   ")

    def test_run_saves_snapshot_on_selector_failure(self, tmp_path):
        scraper = WeWorkRemotelyScraper(snapshot_dir=str(tmp_path))
        broken_html = "<html><body><div>Changed DOM</div></body></html>"

        with (
            patch.object(scraper, "human_delay"),
            patch.object(scraper, "fetch", return_value=broken_html),
        ):
            results = scraper.run()

        assert results == []
        snapshot = tmp_path / "weworkremotely_selector_failure.html"
        assert snapshot.exists()
        assert "Changed DOM" in snapshot.read_text(encoding="utf-8")

    def test_unexpected_parser_error_is_logged_and_raised(self, caplog):
        with patch(
            "automation.scrapers.sources.weworkremotely._WWRHTMLParser.feed",
            side_effect=RuntimeError("boom"),
        ):
            with caplog.at_level("ERROR"):
                with pytest.raises(RuntimeError, match="boom"):
                    self.scraper.parse("<section class='jobs'></section>")
        assert "Unexpected error parsing We Work Remotely HTML" in caplog.text


class TestWeWorkRemotelyHTMLParserEdgeCases:
    def setup_method(self):
        self.scraper = WeWorkRemotelyScraper()

    def test_void_elements_do_not_corrupt_logo_or_tag_stack(self):
        html = """
        <section class="jobs">
          <ul>
            <li>
              <div class="tooltip--flag-logo">
                <a href="/company/logo-co"><img src="/logo.png"><br><hr></a>
              </div>
              <a href="/remote-jobs/logo-co-python-dev">
                <span class="company">Logo Co</span>
                <br>
                <span class="title">Python Dev</span>
              </a>
              <p class="description">Line 1<br/>Line 2</p>
            </li>
          </ul>
        </section>
        """
        results = self.scraper.parse(html)
        assert len(results) == 1
        assert results[0]["company_name"] == "Logo Co"
        assert results[0]["title"] == "Python Dev"
        assert results[0]["source_url"] == "https://weworkremotely.com/remote-jobs/logo-co-python-dev"

    def test_unclosed_li_tags_do_not_bleed_or_drop_listings(self):
        html = """
        <section class="jobs">
          <ul>
            <li>
              <a href="/remote-jobs/first-co-role-one">
                <span class="company">First Co</span>
                <span class="title">Role One</span>
              </a>
            <li>
              <a href="/remote-jobs/second-co-role-two">
                <span class="company">Second Co</span>
                <span class="title">Role Two</span>
              </a>
          </ul>
        </section>
        """
        results = self.scraper.parse(html)
        assert len(results) == 2
        assert results[0]["company_name"] == "First Co"
        assert results[0]["title"] == "Role One"
        assert results[1]["company_name"] == "Second Co"
        assert results[1]["title"] == "Role Two"

    def test_nested_li_inside_description_keeps_outer_listing_intact(self):
        html = """
        <section class="jobs">
          <ul>
            <li>
              <a href="/remote-jobs/nested-co-api-dev">
                <span class="company">Nested Co</span>
                <span class="title">API Dev</span>
              </a>
              <div class="description">
                Responsibilities:
                <ul>
                  <li>Build FastAPI endpoints</li>
                  <li>Write pytest coverage</li>
                </ul>
              </div>
              <span class="salary">$90,000 USD</span>
            </li>
          </ul>
        </section>
        """
        results = self.scraper.parse(html)
        assert len(results) == 1
        assert results[0]["company_name"] == "Nested Co"
        assert results[0]["salary_text"] == "$90,000 USD"
        assert "Build FastAPI endpoints" in (results[0]["description"] or "")


class TestURLCanonicalizationAndDedup:
    def test_strips_tracking_params_and_fragments(self):
        canonical = _canonicalize_url(
            DEFAULT_BASE_URL,
            "/remote-jobs/acme-dev/?utm_source=x&utm_medium=y&ref=abc&page=2#apply",
        )
        assert canonical == "https://weworkremotely.com/remote-jobs/acme-dev?page=2"

    def test_rejects_non_wwr_host(self):
        assert _canonicalize_url(DEFAULT_BASE_URL, "https://evil.example.com/remote-jobs/fake") is None

    def test_rejects_non_http_scheme(self):
        assert _canonicalize_url(DEFAULT_BASE_URL, "javascript:alert(1)") is None
        assert _canonicalize_url(DEFAULT_BASE_URL, "mailto:jobs@weworkremotely.com") is None

    def test_deduplicates_identical_canonical_urls_in_same_parse(self):
        html = """
        <section class="jobs">
          <ul>
            <li>
              <a href="/remote-jobs/dup-co-engineer?utm_source=feed">
                <span class="company">Dup Co</span>
                <span class="title">Engineer</span>
              </a>
            </li>
            <li>
              <a href="https://weworkremotely.com/remote-jobs/dup-co-engineer/?ref=top#details">
                <span class="company">Dup Co</span>
                <span class="title">Engineer Duplicate</span>
              </a>
            </li>
          </ul>
        </section>
        """
        scraper = WeWorkRemotelyScraper()
        results = scraper.parse(html)
        assert len(results) == 1
        assert results[0]["source_url"] == "https://weworkremotely.com/remote-jobs/dup-co-engineer"


class TestFalsePositivesAndFieldLimits:
    def test_experience_rejects_calendar_years_and_implausible_values(self):
        assert _parse_experience_fields("2026", None) == (None, None, None)
        assert _parse_experience_fields("75 years", None) == (None, None, None)
        assert _parse_experience_fields(None, "Founded in 2026 with team of 50 using Python 3.") == (
            None,
            None,
            None,
        )

    def test_normalizes_www_host_for_deduplication(self):
        html = """
        <section class="jobs">
          <ul>
            <li>
              <a href="https://www.weworkremotely.com/remote-jobs/host-co-dev">
                <span class="company">Host Co</span>
                <span class="title">Dev</span>
              </a>
            </li>
            <li>
              <a href="https://weworkremotely.com/remote-jobs/host-co-dev/">
                <span class="company">Host Co</span>
                <span class="title">Dev Duplicate</span>
              </a>
            </li>
          </ul>
        </section>
        """
        scraper = WeWorkRemotelyScraper()
        results = scraper.parse(html)
        assert len(results) == 1
        assert results[0]["source_url"] == "https://weworkremotely.com/remote-jobs/host-co-dev"

    def test_salary_rejects_false_positives(self):
        assert _parse_salary_text("$0", None) is None
        assert _parse_salary_text("Save $50 coupon for new users", None) is None
        assert _parse_salary_text(None, "Up to 99% uptime and 20ms latency in 2026") is None

    def test_salary_preserved_when_unrelated_non_salary_word_present(self):
        description = "Scale our API serving 1M users. Compensation: $90,000 - $120,000 USD."
        assert _parse_salary_text(None, description) == "$90,000 - $120,000 USD"

    def test_long_fields_are_truncated_to_255_and_validate(self):
        long_company = "A" * 300
        long_title = "B" * 300
        long_slug = "role-" + ("x" * 300)
        html = f"""
        <section class="jobs">
          <ul>
            <li>
              <a href="/remote-jobs/{long_slug}">
                <span class="company">{long_company}</span>
                <span class="title">{long_title}</span>
              </a>
            </li>
          </ul>
        </section>
        """
        scraper = WeWorkRemotelyScraper()
        results = scraper.parse(html)
        assert len(results) == 1
        item = results[0]
        assert len(item["company_name"]) == MAX_FIELD_LEN
        assert len(item["title"]) == MAX_FIELD_LEN
        assert len(item["source_identifier"]) <= MAX_FIELD_LEN
        RawScraperItem.model_validate(item)

    def test_source_identifier_hash_prevents_prefix_collision(self):
        prefix = "r" * 260
        id_a = _build_source_identifier(f"https://weworkremotely.com/remote-jobs/{prefix}-a")
        id_b = _build_source_identifier(f"https://weworkremotely.com/remote-jobs/{prefix}-b")
        assert len(id_a) <= MAX_FIELD_LEN
        assert len(id_b) <= MAX_FIELD_LEN
        assert id_a != id_b


class TestWeWorkRemotelyFetchErrors:
    def _mock_client_get(self, side_effect=None, status_code=200, text=""):
        response = MagicMock()
        response.status_code = status_code
        response.text = text
        response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__enter__ = lambda s: s
        mock_client.__exit__ = MagicMock(return_value=False)
        if side_effect is not None:
            mock_client.get.side_effect = side_effect
        else:
            mock_client.get.return_value = response
        return mock_client

    def test_fetch_maps_429_to_rate_limited_error(self):
        scraper = WeWorkRemotelyScraper()
        mock_client = self._mock_client_get(status_code=429)
        with patch("automation.scrapers.sources.weworkremotely.httpx.Client", return_value=mock_client):
            with pytest.raises(RateLimitedError):
                scraper.fetch(DEFAULT_BASE_URL)

    def test_fetch_maps_403_to_access_denied_error(self):
        scraper = WeWorkRemotelyScraper()
        mock_client = self._mock_client_get(status_code=403)
        with patch("automation.scrapers.sources.weworkremotely.httpx.Client", return_value=mock_client):
            with pytest.raises(AccessDeniedError):
                scraper.fetch(DEFAULT_BASE_URL)

    def test_fetch_maps_timeout_to_network_timeout_error(self):
        scraper = WeWorkRemotelyScraper()
        mock_client = self._mock_client_get(side_effect=httpx.TimeoutException("timed out"))
        with patch("automation.scrapers.sources.weworkremotely.httpx.Client", return_value=mock_client):
            with pytest.raises(NetworkTimeoutError):
                scraper.fetch(DEFAULT_BASE_URL)


class TestWeWorkRemotelyRegistry:
    def test_source_is_approved_and_registered(self):
        assert is_source_approved("weworkremotely") is True
        assert _SCRAPER_CLASS_MAP["weworkremotely"] is WeWorkRemotelyScraper

    def test_get_scraper_class_resolves_with_healthy_db_row(self):
        conn = _make_mock_conn([
            (
                "weworkremotely",
                "We Work Remotely",
                "https://weworkremotely.com",
                True,
                "healthy",
            )
        ])
        assert get_scraper_class("weworkremotely", conn=conn) is WeWorkRemotelyScraper

    def test_load_registry_from_db_includes_weworkremotely(self):
        conn = _make_mock_conn([
            (
                "weworkremotely",
                "We Work Remotely",
                "https://weworkremotely.com",
                True,
                "healthy",
            )
        ])
        registry = load_registry_from_db(conn)
        assert "weworkremotely" in registry
        assert registry["weworkremotely"]["scraper_cls"] is WeWorkRemotelyScraper

    def test_fresh_process_registry_resolution_without_manual_import(self):
        code = (
            "from unittest.mock import MagicMock; "
            "from automation.scrapers.registry import get_scraper_class; "
            "cur = MagicMock(); "
            "cur.__enter__ = lambda s: s; "
            "cur.__exit__ = MagicMock(return_value=False); "
            "cur.fetchall.return_value = ["
            "('weworkremotely', 'We Work Remotely', 'https://weworkremotely.com', True, 'healthy')"
            "]; "
            "conn = MagicMock(); "
            "conn.cursor.return_value = cur; "
            "cls = get_scraper_class('weworkremotely', conn=conn); "
            "print(cls.__name__)"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        assert proc.stdout.strip() == "WeWorkRemotelyScraper"
