"""Remotive remote-jobs scraper (BE-79).

This module intentionally uses the Python standard library for HTML parsing so
the scraper remains deterministic and does not add a new runtime dependency.
The parser supports synthetic fixtures and public listing HTML, while the
network fetcher uses the project's existing requests dependency.
"""

import hashlib
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Union
from urllib.parse import (
    parse_qsl,
    urlencode,
    urljoin,
    urlsplit,
    urlunsplit,
)

import requests

from automation.scrapers.base import (
    AccessDeniedError,
    BaseScraper,
    NetworkTimeoutError,
    RateLimitedError,
    ScraperException,
)
from automation.scrapers.normalizer import normalize_experience
from automation.scrapers.registry import register_scraper

_TRACKING_PARAMETERS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
}


class _Node:
    def __init__(
        self,
        tag: str,
        attrs: Optional[Dict[str, Optional[str]]] = None,
        parent: Optional["_Node"] = None,
    ) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.parent = parent
        self.children: List["_Node"] = []
        self.content: List[Union[str, "_Node"]] = []

    def text(self) -> str:
        pieces: List[str] = []

        def visit(node: "_Node") -> None:
            for part in node.content:
                if isinstance(part, str):
                    pieces.append(part)
                else:
                    visit(part)

        visit(self)
        return re.sub(r"\s+", " ", "".join(pieces)).strip()

    def attr(self, name: str) -> str:
        value = self.attrs.get(name)
        return value.strip() if isinstance(value, str) else ""

    def classes(self) -> List[str]:
        return self.attr("class").lower().split()


class _DOMParser(HTMLParser):
    """A small forgiving DOM parser suitable for malformed HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("document")
        self.stack = [self.root]

    def handle_starttag(
        self,
        tag: str,
        attrs: List[tuple],
    ) -> None:
        attr_map = {name.lower(): value for name, value in attrs}
        node = _Node(tag.lower(), attr_map, self.stack[-1])
        self.stack[-1].children.append(node)
        self.stack[-1].content.append(node)
        if tag.lower() not in {
            "area",
            "base",
            "br",
            "hr",
            "img",
            "input",
            "link",
            "meta",
        }:
            self.stack.append(node)

    def handle_startendtag(
        self,
        tag: str,
        attrs: List[tuple],
    ) -> None:
        attr_map = {name.lower(): value for name, value in attrs}
        node = _Node(tag.lower(), attr_map, self.stack[-1])
        self.stack[-1].children.append(node)
        self.stack[-1].content.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data: str) -> None:
        self.stack[-1].content.append(data)


def _walk(node: _Node) -> List[_Node]:
    nodes = [node]
    for child in node.children:
        nodes.extend(_walk(child))
    return nodes


def _clean_optional(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


class RemotiveScraper(BaseScraper):
    """Scraper for Remotive public remote job listings."""

    def __init__(
        self,
        source_id: str = "remotive",
        base_url: str = "https://remotive.com/remote-jobs",
    ) -> None:
        super().__init__(source_id=source_id, base_url=base_url)

    def fetch(self, url: str) -> str:
        try:
            response = requests.get(
                url,
                timeout=20,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (compatible; "
                        "AI-Powered-CRM-Outreach-Automation/1.0)"
                    )
                },
            )
        except requests.Timeout as exc:
            raise NetworkTimeoutError(str(exc)) from exc
        except requests.RequestException as exc:
            raise ScraperException(f"Remotive request failed: {exc}") from exc

        if response.status_code == 429:
            raise RateLimitedError("Remotive returned HTTP 429")
        if response.status_code == 403:
            raise AccessDeniedError("Remotive returned HTTP 403")
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            raise ScraperException(
                f"Remotive returned HTTP {response.status_code}"
            ) from exc
        return response.text

    def parse(self, content: str) -> List[Dict[str, Any]]:
        if not content or not content.strip():
            return []

        parser = _DOMParser()
        parser.feed(content)
        parser.close()

        records: List[Dict[str, Any]] = []
        seen_urls = set()

        anchors = (node for node in _walk(parser.root) if node.tag == "a")
        for anchor in anchors:
            href = anchor.attr("href")
            if not href or not re.search(r"/remote(?:-?jobs)?/", href, re.I):
                continue

            ignored_path = r"/(?:category|tag|et-|cl-|join|job-alert)"
            if re.search(ignored_path, href, re.I):
                continue

            card = self._find_card(anchor)
            card_text = card.text()
            title, anchor_company = self._title_and_company(anchor, card)
            if not title:
                continue

            try:
                source_url = urljoin(self.base_url, href)
                source_url = self._canonicalize_url(source_url)
                parsed_url = urlsplit(source_url)
                if (
                    parsed_url.scheme.lower() not in {"http", "https"}
                    or parsed_url.hostname
                    not in {"remotive.com", "www.remotive.com"}
                ):
                    continue
            except ValueError:
                continue

            source_identifier = parsed_url.path.rstrip("/").rsplit("/", 1)[-1]
            if not source_identifier:
                continue
            if parsed_url.query:
                source_identifier = (
                    f"{source_identifier}-"
                    f"{hashlib.sha256(source_url.encode('utf-8')).hexdigest()}"
                )
            if len(source_identifier) > 255:
                source_identifier = hashlib.sha256(
                    source_url.encode("utf-8")
                ).hexdigest()
            if source_url in seen_urls:
                continue

            organization_name = self._organization_name(card, anchor_company)
            if not organization_name:
                continue
            seen_urls.add(source_url)

            description = self._description(card)
            experience_text = self._experience_text(card_text)
            salary_text = self._salary(card)

            records.append(
                {
                    "source_identifier": source_identifier,
                    "source_url": source_url,
                    "company_name": organization_name,
                    "title": title,
                    "description": description,
                    "opportunity_type": "job",
                    "experience_text": experience_text,
                    "salary_text": salary_text,
                    "location": "Remote",
                }
            )

        return records

    @staticmethod
    def _canonicalize_url(source_url: str) -> str:
        parsed_url = urlsplit(source_url)
        hostname = (parsed_url.hostname or "").lower()
        if hostname == "www.remotive.com":
            hostname = "remotive.com"

        port = parsed_url.port
        if port is not None and not (
            (parsed_url.scheme.lower() == "http" and port == 80)
            or (parsed_url.scheme.lower() == "https" and port == 443)
        ):
            hostname = f"{hostname}:{port}"

        query = urlencode(
            [
                (key, value)
                for key, value in parse_qsl(
                    parsed_url.query, keep_blank_values=True
                )
                if key.casefold() not in _TRACKING_PARAMETERS
                and not key.casefold().startswith("utm_")
            ]
        )
        return urlunsplit(
            (
                parsed_url.scheme.lower(),
                hostname,
                parsed_url.path,
                query,
                "",
            )
        )

    def _find_card(self, anchor: _Node) -> _Node:
        card = anchor
        node = anchor.parent
        for _ in range(4):
            if node is None:
                break
            card = node
            classes = " ".join(node.classes())
            tag_id = (node.attr("id") or "").lower()
            if (
                node.tag in {"article", "li"}
                or "job" in classes
                or "listing" in classes
                or "job" in tag_id
            ):
                break
            node = node.parent
        return card

    def _title_and_company(
        self,
        anchor: _Node,
        card: _Node,
    ) -> tuple[Optional[str], Optional[str]]:
        candidates: List[_Node] = []
        for node in _walk(card):
            if node.tag in {"h1", "h2", "h3", "h4"}:
                candidates.append(node)
        candidates.append(anchor)

        for node in candidates:
            text = node.text()
            if not text:
                continue
            text = re.sub(
                r"\bview job\b.*$", "", text, flags=re.I
            ).strip(" •-|")
            if "•" in text:
                title, company = (part.strip() for part in text.split("•", 1))
                title = re.sub(r"\b(Remote)\b$", "", title, flags=re.I).strip()
                company = re.split(
                    r"(?:\d+\s*(?:-|–|—|to)\s*\d+\s*(?:yrs?|years?)|"
                    r"\b(?:we are|responsibilities|requirements)\b)",
                    company,
                    maxsplit=1,
                    flags=re.I,
                )[0].strip()
                if title:
                    return title, company or None
            if " - " in text:
                title, company = (
                    part.strip() for part in text.split(" - ", 1)
                )
                if title:
                    return title, company or None
            if text.lower() not in {"view job", "apply", "remote"}:
                return re.sub(r"\s+", " ", text).strip(), None
        return None, None

    def _organization_name(
        self,
        card: _Node,
        anchor_company: Optional[str],
    ) -> Optional[str]:
        for node in _walk(card):
            attributes = " ".join(
                [
                    node.attr("itemprop"),
                    node.attr("class"),
                    node.attr("data-company"),
                ]
            ).lower()
            if "company" in attributes or "organization" in attributes:
                value = node.attr("data-company") or node.text()
                value = _clean_optional(value)
                if value:
                    return value
        return _clean_optional(anchor_company)

    def _description(self, card: _Node) -> Optional[str]:
        for node in _walk(card):
            attributes = " ".join(
                [node.attr("itemprop"), node.attr("class"), node.attr("name")]
            ).lower()
            if "description" in attributes:
                value = _clean_optional(node.text())
                if value:
                    return value
        for node in _walk(card):
            if node.tag == "p":
                value = _clean_optional(node.text())
                if value and len(value) >= 40:
                    return value
        return None

    def _experience_text(self, card_text: str) -> Optional[str]:
        experience_min, experience_max = self._experience(card_text)
        if experience_min is None or experience_max is None:
            return None
        if experience_min == 0:
            return "No experience required"
        if experience_min == experience_max:
            return f"{experience_min} years experience"
        return f"{experience_min}-{experience_max} years experience"

    def _experience(
        self,
        card_text: str,
    ) -> tuple[Optional[int], Optional[int]]:
        year_value = r"\d+\s*(?:(?:-|to)\s*\d+\s*)?\+?\s*(?:yrs?|years?)"
        ambiguous_experience = (
            r"\b\d+\s+(?:or|/)\s*\d+\s*(?:yrs?|years?)\s+"
            r"(?:of\s+)?experience\b"
            r"|\bexperience\b[^.;]{0,40}\b\d+\s+or\s+\d+\s*"
            r"(?:yrs?|years?)\b"
            r"|\b\d+\s*(?:yrs?|years?)\s+or\s+\d+\s*"
            r"(?:yrs?|years?)\s+(?:of\s+)?experience\b"
        )
        if re.search(ambiguous_experience, card_text, re.I):
            return None, None

        experience_patterns = (
            r"\bno\s+experience\b",
            r"\bfresher\b",
            (
                rf"\bexperience\b\s*"
                rf"(?:(?:required|preferred|needed|of)\s*)?[:,-]?\s*"
                rf"{year_value}"
            ),
            rf"\b{year_value}\s+(?:of\s+)?experience\b",
        )
        matches = [
            match.group(0)
            for pattern in experience_patterns
            for match in re.finditer(pattern, card_text, re.I)
        ]
        if not matches:
            return None, None

        values = {normalize_experience(match) for match in matches}
        if len(values) != 1:
            return None, None
        return values.pop() or (None, None)

    def _salary(self, card: _Node) -> Optional[str]:
        for node in _walk(card):
            attributes = " ".join(
                [node.attr("itemprop"), node.attr("class"), node.attr("name")]
            ).lower()
            salary_attributes = ("salary", "pay", "compensation")
            if any(word in attributes for word in salary_attributes):
                value = _clean_optional(node.text())
                if value:
                    return value

        card_text = card.text()
        salary_match = re.search(
            r"(?:usd|eur|gbp|cad|aud|[$€£₹]\s*)"
            r"[0-9][0-9,.\s]*(?:[kK]|thousand)?"
            r"(?:\s*(?:-|–|—|to)\s*(?:usd|eur|gbp|cad|aud|[$€£₹]\s*)?"
            r"[0-9][0-9,.\s]*(?:[kK]|thousand)?"
            r"(?:\s*/?\s*(?:hour|month|year|annum))?)",
            card_text,
            re.I,
        )
        if salary_match:
            return re.sub(r"\s+", " ", salary_match.group(0)).strip(" ,")
        return None


register_scraper("remotive", RemotiveScraper)
