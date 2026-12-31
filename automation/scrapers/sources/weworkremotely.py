"""
We Work Remotely Scraper (BE-80).

Parses public remote job listings from We Work Remotely without bypassing
rate limits or anti-bot protections. Output items align with the backend
``RawScraperItem`` ingest contract in ``backend/app/api/v1/webhooks.py``.
"""

import hashlib
from html.parser import HTMLParser
import logging
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from automation.scrapers.base import (
    AccessDeniedError,
    BaseScraper,
    NetworkTimeoutError,
    RateLimitedError,
    SelectorNotFoundError,
)
from automation.scrapers.normalizer import normalize_experience, normalize_salary

logger = logging.getLogger(__name__)

SOURCE_NAME = "weworkremotely"
DEFAULT_BASE_URL = "https://weworkremotely.com"
DEFAULT_TIMEOUT = 15.0
USER_AGENT = "AI-CRM-LeadBot/1.0 (+public-job-feed-reader)"
MAX_FIELD_LEN = 255
MAX_EXPERIENCE_YEARS = 50

_ALLOWED_HOSTS: Set[str] = {
    "weworkremotely.com",
    "www.weworkremotely.com",
}

_TRACKING_PARAMS: Set[str] = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_id",
    "source",
    "trk",
}

_VOID_ELEMENTS: Set[str] = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

_EXPERIENCE_SNIPPET_RE = re.compile(
    r"(?:\b(?:fresher|no experience)\b|"
    r"\b(\d{1,2})\s*(?:-|to|–|—)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b|"
    r"\b(\d{1,2})\+?\s*(?:years?|yrs?)\b)",
    re.IGNORECASE,
)

_YEAR_ONLY_RE = re.compile(r"^\d{4}$")

_SALARY_SNIPPET_RE = re.compile(
    r"(?:"
    r"[$€£₹]\s?\d[\d,]*(?:\.\d+)?(?:\s*[kK])?"
    r"(?:\s*(?:-|to|–|—)\s*[$€£₹]?\s?\d[\d,]*(?:\.\d+)?(?:\s*[kK])?)?"
    r"(?:\s*(?:USD|EUR|GBP|INR|CAD|AUD|per\s+year|/\s*yr|/\s*year|annually))?"
    r"|"
    r"\b\d[\d,]*(?:\.\d+)?(?:\s*[kK])?"
    r"(?:\s*(?:-|to|–|—)\s*\d[\d,]*(?:\.\d+)?(?:\s*[kK])?)?"
    r"\s*(?:USD|EUR|GBP|INR|CAD|AUD)\b"
    r")",
    re.IGNORECASE,
)

_ZERO_SALARY_RE = re.compile(r"^[$€£₹]\s?0+(?:\.0+)?$")
_NON_SALARY_TRAILING_RE = re.compile(
    r"^\s*(?:coupon|discount|credit|users?|customers?|requests?|ms|px|mb|gb|%)\b",
    re.IGNORECASE,
)


def _clean_text(value: Optional[str]) -> Optional[str]:
    """Collapses whitespace and returns None if the resulting string is empty."""
    if not value:
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    return cleaned or None


def _truncate_field(value: str, max_len: int = MAX_FIELD_LEN) -> str:
    """Truncates a required string field cleanly to ``max_len`` characters."""
    cleaned = value.strip()
    if len(cleaned) <= max_len:
        return cleaned
    logger.warning(
        "Truncating field from %d to %d characters for source '%s'.",
        len(cleaned),
        max_len,
        SOURCE_NAME,
    )
    return cleaned[:max_len].rstrip()


def _build_source_identifier(canonical_url: str) -> str:
    """Builds a deterministic <=255 char identifier from a canonical WWR URL."""
    path = urlsplit(canonical_url).path.strip("/")
    slug = path.removeprefix("remote-jobs/").strip("/")
    raw_id = slug or canonical_url
    if len(raw_id) <= MAX_FIELD_LEN:
        return raw_id

    digest = hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:8]
    prefix_len = MAX_FIELD_LEN - len(digest) - 1
    return f"{raw_id[:prefix_len].rstrip('-/')}-{digest}"


def _is_valid_experience_range(parsed: Optional[Tuple[int, int]]) -> bool:
    """Rejects implausible experience bounds (e.g., >50 years or calendar years)."""
    if parsed is None:
        return False
    min_exp, max_exp = parsed
    return 0 <= min_exp <= max_exp <= MAX_EXPERIENCE_YEARS


def _parse_single_experience(candidate: str) -> Optional[Tuple[str, int, int]]:
    """Parses one candidate experience string, rejecting false positives."""
    cleaned = _clean_text(candidate)
    if not cleaned or _YEAR_ONLY_RE.fullmatch(cleaned):
        return None

    match = _EXPERIENCE_SNIPPET_RE.search(cleaned)
    if not match:
        return None

    snippet = match.group(0).strip()
    parsed = normalize_experience(snippet)
    if not _is_valid_experience_range(parsed):
        return None

    min_exp, max_exp = parsed  # type: ignore[misc]
    return snippet, min_exp, max_exp


def _parse_experience_fields(
    explicit_text: Optional[str],
    description: Optional[str],
) -> Tuple[Optional[str], Optional[int], Optional[int]]:
    """Extracts (experience_text, experience_min, experience_max)."""
    for candidate in (explicit_text, description):
        if not candidate:
            continue
        result = _parse_single_experience(candidate)
        if result is not None:
            return result
    return None, None, None


def _parse_single_salary(candidate: str) -> Optional[str]:
    """Parses one candidate salary string, filtering local false positives."""
    cleaned = _clean_text(candidate)
    if not cleaned:
        return None

    for match in _SALARY_SNIPPET_RE.finditer(cleaned):
        snippet = match.group(0).strip()
        if _ZERO_SALARY_RE.fullmatch(snippet):
            continue
        trailing = cleaned[match.end():match.end() + 16]
        if _NON_SALARY_TRAILING_RE.match(trailing):
            continue
        parsed = normalize_salary(snippet)
        if parsed is not None:
            return parsed["normalized"]
    return None


def _parse_salary_text(
    explicit_text: Optional[str],
    description: Optional[str],
) -> Optional[str]:
    """Extracts normalized salary text using the shared normalizer."""
    for candidate in (explicit_text, description):
        if not candidate:
            continue
        result = _parse_single_salary(candidate)
        if result is not None:
            return result
    return None


def _new_entry(classes: Set[str]) -> Dict[str, Any]:
    """Creates a fresh accumulator dictionary for one ``<li>`` job entry."""
    return {
        "classes": classes,
        "hrefs": [],
        "company": [],
        "title": [],
        "description": [],
        "salary": [],
        "experience": [],
    }


def _classify_field(tag: str, classes: Set[str]) -> Optional[str]:
    """Maps an HTML tag + CSS classes to a raw entry field name."""
    if tag == "span":
        if "company" in classes and "region" not in classes:
            return "company"
        for name in ("title", "salary", "experience"):
            if name in classes:
                return name
        return None
    if tag in ("p", "div"):
        for name in ("description", "salary", "experience"):
            if name in classes:
                return name
    return None


def _strip_tracking_params(query: str) -> str:
    """Removes known tracking query parameters and sorts remaining pairs."""
    if not query:
        return ""
    kept = [
        (k, v)
        for k, v in parse_qsl(query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    ]
    kept.sort()
    return urlencode(kept)


def _canonicalize_url(base_url: str, href: str) -> Optional[str]:
    """Resolves, validates host/scheme, and canonicalizes a WWR listing URL."""
    raw = href.strip()
    if not raw or raw.startswith("#"):
        return None

    resolved = urljoin(base_url.rstrip("/") + "/", raw)
    parts = urlsplit(resolved)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return None

    hostname = parts.hostname.lower()
    if hostname not in _ALLOWED_HOSTS:
        return None
    if hostname == "www.weworkremotely.com":
        hostname = "weworkremotely.com"

    port = parts.port
    default_port = 80 if scheme == "http" else 443
    netloc = hostname if port in (None, default_port) else f"{hostname}:{port}"

    path = re.sub(r"/{2,}", "/", parts.path).rstrip("/") or "/"
    query = _strip_tracking_params(parts.query)
    return urlunsplit((scheme, netloc, path, query, ""))


class _WWRHTMLParser(HTMLParser):
    """
    Stdlib HTML parser for We Work Remotely ``<section class="jobs">`` lists.

    Handles HTML5 void elements without stack drift as well as unclosed
    and nested ``<li>`` tags without bleeding text across adjacent job items.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found_jobs_section: bool = False
        self.entries: List[Dict[str, Any]] = []

        self._section_depth: int = 0
        self._jobs_section_depth: Optional[int] = None
        self._current_entry: Optional[Dict[str, Any]] = None
        self._nested_list_depth: int = 0
        self._nested_li_depth: int = 0
        # Stack items: (tag, field_name, inside_logo_flag)
        self._tag_stack: List[Tuple[str, Optional[str], bool]] = []

    def _in_jobs_section(self) -> bool:
        return self._jobs_section_depth is not None

    def _inside_logo(self) -> bool:
        return bool(self._tag_stack and self._tag_stack[-1][2])

    def _finalize_entry(self) -> None:
        if self._current_entry is not None:
            self.entries.append(self._current_entry)
        self._current_entry = None
        self._nested_list_depth = 0
        self._nested_li_depth = 0
        self._tag_stack = []

    def _start_li(self, classes: Set[str]) -> None:
        if self._current_entry is None:
            self._current_entry = _new_entry(classes)
            self._nested_list_depth = 0
            self._nested_li_depth = 0
            self._tag_stack = []
            return

        if self._nested_list_depth > 0:
            self._nested_li_depth += 1
            return

        # Unclosed previous job <li>: flush it before starting the next item.
        self._finalize_entry()
        self._current_entry = _new_entry(classes)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").lower().split())

        if tag == "section":
            self._section_depth += 1
            if "jobs" in classes and not self._in_jobs_section():
                self._jobs_section_depth = self._section_depth
                self.found_jobs_section = True
            return

        if not self._in_jobs_section():
            return

        if tag == "li":
            self._start_li(classes)
            return

        if self._current_entry is None:
            return

        if tag in ("ul", "ol"):
            self._nested_list_depth += 1

        in_logo = self._inside_logo() or ("tooltip--flag-logo" in classes)
        if tag == "a" and not in_logo:
            href = attr_map.get("href", "").strip()
            if href:
                self._current_entry["hrefs"].append(href)

        if tag in _VOID_ELEMENTS:
            return

        field = _classify_field(tag, classes)
        self._tag_stack.append((tag, field, in_logo))

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        # Void/self-closing elements never need closing tags on the stack.
        if tag.lower() in _VOID_ELEMENTS:
            return
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_ELEMENTS:
            return

        if tag == "section" and self._section_depth > 0:
            if self._jobs_section_depth == self._section_depth:
                self._finalize_entry()
                self._jobs_section_depth = None
            self._section_depth -= 1
            return

        if self._current_entry is None:
            return

        if tag == "li":
            if self._nested_li_depth > 0:
                self._nested_li_depth -= 1
            else:
                self._finalize_entry()
            return

        if tag in ("ul", "ol"):
            if self._nested_list_depth > 0:
                self._nested_list_depth -= 1
            else:
                self._finalize_entry()
            return

        self._pop_tag(tag)

    def _pop_tag(self, tag: str) -> None:
        for idx in range(len(self._tag_stack) - 1, -1, -1):
            if self._tag_stack[idx][0] == tag:
                del self._tag_stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._current_entry is None:
            return
        for _, field, _ in reversed(self._tag_stack):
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
        """Selects and canonicalizes the best allowed WWR job URL."""
        preferred = [h for h in hrefs if "/remote-jobs/" in h]
        fallback = [h for h in hrefs if "/remote-jobs/" not in h and "/company/" not in h]

        for href in preferred + fallback:
            canonical = _canonicalize_url(self.base_url, href)
            if canonical is not None:
                return canonical
        return None

    def _build_record(self, entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Converts one raw parser entry into a ``RawScraperItem``-compatible dict."""
        classes = entry["classes"]
        if "view-all" in classes or "ad" in classes:
            return None

        company_name = _clean_text(" ".join(entry["company"]))
        title = _clean_text(" ".join(entry["title"]))
        source_url = self._select_job_url(entry["hrefs"])

        if not company_name or not title or not source_url:
            logger.debug(
                "Skipping malformed We Work Remotely entry "
                "(company_name=%r, title=%r, source_url=%r).",
                company_name,
                title,
                source_url,
            )
            return None

        company_name = _truncate_field(company_name)
        title = _truncate_field(title)
        source_identifier = _build_source_identifier(source_url)

        description = _clean_text(" ".join(entry["description"]))
        explicit_exp = _clean_text(" ".join(entry["experience"]))
        explicit_salary = _clean_text(" ".join(entry["salary"]))

        experience_text, _, _ = _parse_experience_fields(
            explicit_exp, description
        )
        salary_text = _parse_salary_text(explicit_salary, description)

        return {
            "source_identifier": source_identifier,
            "source_url": source_url,
            "company_name": company_name,
            "title": title,
            "description": description,
            "opportunity_type": "job",
            "experience_text": experience_text,
            "salary_text": salary_text,
            "location": "Remote",
            "published_at": None,
        }

    def parse(self, content: str) -> List[Dict[str, Any]]:
        """
        Parses We Work Remotely HTML into deduplicated ``RawScraperItem`` dicts.

        Raises:
            SelectorNotFoundError: If no ``<section class="jobs">`` container
                exists in the HTML (triggers snapshot capture in ``BaseScraper``).
        """
        if not content or not content.strip():
            raise SelectorNotFoundError(
                "Empty HTML received from We Work Remotely; expected <section class='jobs'>."
            )

        parser = _WWRHTMLParser()
        try:
            parser.feed(content)
            parser.close()
        except Exception:
            logger.exception("Unexpected error parsing We Work Remotely HTML.")
            raise

        if not parser.found_jobs_section:
            raise SelectorNotFoundError(
                "Could not find <section class='jobs'> container in We Work Remotely HTML."
            )

        listings: List[Dict[str, Any]] = []
        seen_urls: Set[str] = set()
        seen_ids: Set[str] = set()

        for entry in parser.entries:
            try:
                record = self._build_record(entry)
            except Exception:
                logger.warning(
                    "Unexpected error normalizing We Work Remotely entry; skipping.",
                    exc_info=True,
                )
                continue

            if record is None:
                continue

            url = record["source_url"]
            sid = record["source_identifier"]
            if url in seen_urls or sid in seen_ids:
                logger.debug(
                    "Skipping duplicate We Work Remotely listing (id=%r, url=%r).",
                    sid,
                    url,
                )
                continue

            seen_urls.add(url)
            seen_ids.add(sid)
            listings.append(record)

        return listings
