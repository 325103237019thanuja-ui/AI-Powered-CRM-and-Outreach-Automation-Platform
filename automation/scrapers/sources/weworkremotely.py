"""
We Work Remotely Scraper (BE-80).

Parses public remote job listings from We Work Remotely without bypassing
rate limits or anti-bot protections. Self-registers with the approved
scraper registry under source key ``weworkremotely``.
"""

from html.parser import HTMLParser
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx

from automation.scrapers.base import (
    AccessDeniedError,
    BaseScraper,
    NetworkTimeoutError,
    RateLimitedError,
    SelectorNotFoundError,
)
from automation.scrapers.normalizer import normalize_experience, normalize_salary
from automation.scrapers.registry import register_scraper

logger = logging.getLogger(__name__)

SOURCE_NAME = "weworkremotely"
DEFAULT_BASE_URL = "https://weworkremotely.com"
DEFAULT_TIMEOUT = 15.0
USER_AGENT = "AI-CRM-LeadBot/1.0 (+public-job-feed-reader)"

_EXPERIENCE_SNIPPET_RE = re.compile(
    r"(?:\b(?:fresher|no experience)\b|"
    r"\b\d+\s*(?:-|to)\s*\d+\s*\+?\s*(?:years?|yrs?)\b|"
    r"\b\d+\+?\s*(?:years?|yrs?)\b)",
    re.IGNORECASE,
)

_SALARY_SNIPPET_RE = re.compile(
    r"[$€£₹]\s?\d[\d,]*(?:\.\d+)?(?:\s*[kK])?"
    r"(?:\s*(?:-|to)\s*[$€£₹]?\s?\d[\d,]*(?:\.\d+)?(?:\s*[kK])?)?"
    r"(?:\s*(?:USD|EUR|GBP|INR|per\s+year|/\s*yr|/\s*year|annually))?",
    re.IGNORECASE,
)


def _clean_text(value: Optional[str]) -> Optional[str]:
    """Collapses whitespace and returns None if the resulting string is empty."""
    if not value:
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    return cleaned or None


def _parse_experience_fields(
    explicit_text: Optional[str],
    description: Optional[str],
) -> Tuple[Optional[int], Optional[int]]:
    """Extracts (experience_min, experience_max) using the shared normalizer."""
    candidates: List[str] = []
    if explicit_text:
        candidates.append(explicit_text)
    if description:
        match = _EXPERIENCE_SNIPPET_RE.search(description)
        if match:
            candidates.append(match.group(0))

    for candidate in candidates:
        parsed = normalize_experience(candidate)
        if parsed is not None:
            return parsed
    return None, None


def _parse_salary_text(
    explicit_text: Optional[str],
    description: Optional[str],
) -> Optional[str]:
    """Extracts normalized salary text using the shared normalizer."""
    candidates: List[str] = []
    if explicit_text:
        candidates.append(explicit_text)
    if description:
        match = _SALARY_SNIPPET_RE.search(description)
        if match:
            candidates.append(match.group(0))

    for candidate in candidates:
        parsed = normalize_salary(candidate)
        if parsed is not None:
            return parsed["normalized"]
    return None


class _WWRHTMLParser(HTMLParser):
    """
    Lightweight stdlib HTML parser for We Work Remotely job list pages.

    Tracks ``<section class="jobs">`` blocks and collects raw field buffers
    for each ``<li>`` entry so parsing requires no extra third-party dependency.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found_jobs_section: bool = False
        self.entries: List[Dict[str, Any]] = []

        self._section_depth: int = 0
        self._jobs_section_depth: Optional[int] = None
        self._in_li: bool = False
        self._li_depth: int = 0
        self._li_classes: set = set()
        self._current_entry: Optional[Dict[str, Any]] = None
        self._logo_depth: int = 0
        self._tag_stack: List[Tuple[str, Optional[str]]] = []

    def _in_jobs_section(self) -> bool:
        return self._jobs_section_depth is not None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").lower().split())

        if tag == "section":
            self._section_depth += 1
            if "jobs" in classes and not self._in_jobs_section():
                self._jobs_section_depth = self._section_depth
                self.found_jobs_section = True

        if not self._in_jobs_section():
            return

        if tag == "li" and not self._in_li:
            self._in_li = True
            self._li_depth = 1
            self._li_classes = classes
            self._logo_depth = 0
            self._tag_stack = []
            self._current_entry = {
                "classes": classes,
                "hrefs": [],
                "company": [],
                "title": [],
                "description": [],
                "salary": [],
                "experience": [],
            }
            return

        if not self._in_li or self._current_entry is None:
            return

        if tag == "li":
            self._li_depth += 1

        if "tooltip--flag-logo" in classes or self._logo_depth > 0:
            self._logo_depth += 1

        if tag == "a" and self._logo_depth == 0:
            href = attr_map.get("href", "").strip()
            if href:
                self._current_entry["hrefs"].append(href)

        field: Optional[str] = None
        if tag == "span":
            if "company" in classes and "region" not in classes:
                field = "company"
            elif "title" in classes:
                field = "title"
            elif "salary" in classes:
                field = "salary"
            elif "experience" in classes:
                field = "experience"
        elif tag in ("p", "div"):
            if "description" in classes:
                field = "description"
            elif "salary" in classes:
                field = "salary"
            elif "experience" in classes:
                field = "experience"

        self._tag_stack.append((tag, field))

    def handle_endtag(self, tag: str) -> None:
        if self._in_li:
            if self._logo_depth > 0:
                self._logo_depth -= 1

            if tag == "li":
                self._li_depth -= 1
                if self._li_depth == 0:
                    if self._current_entry is not None:
                        self.entries.append(self._current_entry)
                    self._current_entry = None
                    self._in_li = False
                    self._li_classes = set()
                    self._logo_depth = 0
                    self._tag_stack = []
            elif self._tag_stack:
                for idx in range(len(self._tag_stack) - 1, -1, -1):
                    if self._tag_stack[idx][0] == tag:
                        del self._tag_stack[idx]
                        break

        if tag == "section" and self._section_depth > 0:
            if self._jobs_section_depth == self._section_depth:
                self._jobs_section_depth = None
            self._section_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._in_li or self._current_entry is None:
            return
        for _, field in reversed(self._tag_stack):
            if field is not None:
                self._current_entry[field].append(data)
                break


class WeWorkRemotelyScraper(BaseScraper):
    """Scraper for public remote job listings from We Work Remotely."""

    def __init__(
        self,
        source_id: str = SOURCE_NAME,
        base_url: str = DEFAULT_BASE_URL,
        snapshot_dir: str = "snapshots",
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        super().__init__(
            source_id=source_id,
            base_url=base_url,
            snapshot_dir=snapshot_dir,
        )
        self.timeout = timeout

    def fetch(self, url: str) -> str:
        """Fetches public HTML from We Work Remotely with explicit error mapping."""
        headers = {"User-Agent": USER_AGENT}
        try:
            with httpx.Client(
                timeout=self.timeout,
                follow_redirects=True,
                headers=headers,
            ) as client:
                response = client.get(url)
        except httpx.TimeoutException as exc:
            raise NetworkTimeoutError(
                f"Timed out fetching We Work Remotely URL {url}: {exc}"
            ) from exc

        if response.status_code == 429:
            raise RateLimitedError(
                f"HTTP 429 Too Many Requests received from {url}."
            )
        if response.status_code == 403:
            raise AccessDeniedError(
                f"HTTP 403 Forbidden received from {url}."
            )
        response.raise_for_status()
        return response.text

    def _select_job_url(self, hrefs: List[str]) -> Optional[str]:
        """Selects and resolves the canonical job URL from an entry's links."""
        candidate: Optional[str] = None
        for href in hrefs:
            if "/remote-jobs/" in href:
                candidate = href
                break
        if candidate is None:
            for href in hrefs:
                if "/company/" not in href:
                    candidate = href
                    break
        if not candidate:
            return None

        resolved = urljoin(self.base_url.rstrip("/") + "/", candidate)
        parsed = urlparse(resolved)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None
        return resolved

    def parse(self, content: str) -> List[Dict[str, Any]]:
        """
        Parses We Work Remotely HTML into standardized listing dictionaries.

        Raises:
            SelectorNotFoundError: If no ``<section class="jobs">`` container
                exists in the HTML (triggers snapshot capture in ``BaseScraper``).
        """
        if not content or not content.strip():
            raise SelectorNotFoundError(
                "Empty HTML received from We Work Remotely; expected <section class='jobs'>."
            )

        parser = _WWRHTMLParser()
        parser.feed(content)

        if not parser.found_jobs_section:
            raise SelectorNotFoundError(
                "Could not find <section class='jobs'> container in We Work Remotely HTML."
            )

        listings: List[Dict[str, Any]] = []
        for entry in parser.entries:
            classes = entry["classes"]
            if "view-all" in classes or "ad" in classes:
                continue

            organization_name = _clean_text(" ".join(entry["company"]))
            title = _clean_text(" ".join(entry["title"]))
            source_url = self._select_job_url(entry["hrefs"])

            if not organization_name or not title or not source_url:
                logger.debug(
                    "Skipping malformed We Work Remotely entry "
                    "(organization_name=%r, title=%r, source_url=%r).",
                    organization_name,
                    title,
                    source_url,
                )
                continue

            description = _clean_text(" ".join(entry["description"]))
            explicit_exp = _clean_text(" ".join(entry["experience"]))
            explicit_salary = _clean_text(" ".join(entry["salary"]))

            experience_min, experience_max = _parse_experience_fields(
                explicit_exp, description
            )
            salary_text = _parse_salary_text(explicit_salary, description)

            listings.append(
                {
                    "organization_name": organization_name,
                    "title": title,
                    "description": description,
                    "experience_min": experience_min,
                    "experience_max": experience_max,
                    "salary_text": salary_text,
                    "location": "Remote",
                    "source_url": source_url,
                    "source_name": SOURCE_NAME,
                }
            )

        return listings


register_scraper(SOURCE_NAME, WeWorkRemotelyScraper)
