"""
Unit tests for automation/scrapers/sources/weworkremotely.py (BE-80).

Uses the offline HTML fixture in automation/tests/fixtures/weworkremotely_sample.html
and mocks all HTTP/DB interactions.
"""

from pathlib import Path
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
    SOURCE_NAME,
    WeWorkRemotelyScraper,
)

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "weworkremotely_sample.html"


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

    def test_standard_listing_fields(self):
        results = self.scraper.parse(self.sample_html)
        first = results[0]

        assert first == {
            "organization_name": "Acme Cloud",
            "title": "Junior Python Developer",
            "description": (
                "Build FastAPI services and PostgreSQL pipelines. "
                "Requires 2-4 years of experience."
            ),
            "experience_min": 2,
            "experience_max": 4,
            "salary_text": "$80,000 - $110,000 USD",
            "location": "Remote",
            "source_url": (
                "https://weworkremotely.com/remote-jobs/"
                "acme-cloud-junior-python-developer"
            ),
            "source_name": "weworkremotely",
        }

    def test_fresher_experience_and_inline_salary(self):
        results = self.scraper.parse(self.sample_html)
        second = results[1]

        assert second["organization_name"] == "Northstar Labs"
        assert second["title"] == "Associate QA Engineer"
        assert second["experience_min"] == 0
        assert second["experience_max"] == 0
        assert second["salary_text"] == "$55k - $65k per year"
        assert second["location"] == "Remote"
        assert second["source_url"] == (
            "https://weworkremotely.com/remote-jobs/"
            "northstar-labs-associate-qa-engineer"
        )
        assert second["source_name"] == "weworkremotely"

    def test_missing_optional_fields_are_nullable(self):
        results = self.scraper.parse(self.sample_html)
        third = results[2]

        assert third["organization_name"] == "Pixelcraft Studio"
        assert third["title"] == "Frontend Intern"
        assert third["description"] is None
        assert third["experience_min"] is None
        assert third["experience_max"] is None
        assert third["salary_text"] is None
        assert third["location"] == "Remote"
        assert third["source_name"] == "weworkremotely"

    def test_explicit_single_experience_and_unparseable_salary(self):
        results = self.scraper.parse(self.sample_html)
        fourth = results[3]

        assert fourth["organization_name"] == "Vector Data"
        assert fourth["title"] == "Backend Engineer"
        assert fourth["experience_min"] == 3
        assert fourth["experience_max"] == 3
        assert fourth["salary_text"] is None
        assert fourth["location"] == "Remote"
        assert fourth["source_name"] == "weworkremotely"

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
