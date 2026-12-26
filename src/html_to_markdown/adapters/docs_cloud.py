"""Adapter for official F5 Distributed Cloud documentation."""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.element import PreformattedString

from html_to_markdown.docs_publisher import migration_evidence
from html_to_markdown.errors import (
    AuthenticationWallError,
    NavigationOnlyError,
    NotFoundError,
    ScrapeError,
)
from html_to_markdown.models import DiscoveredPage, ExtractedPage, FetchResult, PageMetadata
from html_to_markdown.urls import (
    DOCS_SOURCE,
    is_migrated_docs_url,
    validate_migrated_docs_url,
    validate_source_url,
)

from .base import SourceAdapter


def _unwrap_publisher_heading_links(content: BeautifulSoup) -> None:
    """Keep headings wrapped in the publisher's generated fragment links."""
    for anchor in content.select('a.group[href^="#"]'):
        if set(anchor.attrs) != {"class", "href"} or set(anchor.get("class", [])) != {
            "group",
            "!no-underline",
        }:
            continue
        children = [
            child for child in anchor.children if isinstance(child, Tag) or str(child).strip()
        ]
        if len(children) != 1 or not isinstance(children[0], Tag):
            continue
        heading = children[0]
        heading_id = heading.get("id")
        if (
            heading.name in {"h1", "h2", "h3", "h4", "h5", "h6"}
            and heading_id
            and anchor["href"] == f"#{heading_id}"
            and not heading.select_one("a[href]")
        ):
            anchor.unwrap()


def _unwrap_authored_card_buttons(content: BeautifulSoup) -> None:
    """Preserve authored documentation cards while dropping their UI button controls."""
    for button in content.select("#f5-docs-content .mdx-custom-component button"):
        prose = button.select_one(":scope > .MuiCard-root > .MuiCardContent-root")
        if prose and prose.select_one("h2, h3, h4") and prose.select_one("p"):
            for icon in prose.select('img[aria-hidden="true"][alt=""]'):
                icon.decompose()
            button.replace_with(prose.extract())


def _lift_leading_code_figures(content: BeautifulSoup) -> None:
    """Keep a publisher figure before the literal code that follows it."""
    for figure in content.select("details > pre > code > figure:first-child"):
        code = figure.parent
        if not isinstance(code, Tag):
            continue
        pre = code.parent
        if not isinstance(pre, Tag) or pre.attrs or code.attrs or figure.attrs:
            continue
        if pre.find_all(recursive=False) != [code] or pre.get_text() != code.get_text():
            continue
        children = [
            child for child in code.children if isinstance(child, Tag) or str(child).strip()
        ]
        if (
            len(children) == 2
            and children[0] is figure
            and isinstance(children[1], NavigableString)
            and not isinstance(children[1], PreformattedString)
            and [node.name for node in figure.find_all(recursive=False)] == ["img", "figcaption"]
        ):
            pre.insert_before(figure.extract())


class DocsCloudAdapter(SourceAdapter):
    source_id = DOCS_SOURCE
    root_url = "https://docs.cloud.f5.com/docs-v2"

    def __init__(self) -> None:
        self.previous_urls: set[str] = set()
        self.migrations: dict[str, str] = {}
        self.migration_holds: dict[str, str] = {}
        self.legacy_discovery = False

    def needs_browser(self, html: str) -> bool:
        if super().needs_browser(html):
            return True
        soup = BeautifulSoup(html, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        return " API for " in title and soup.select_one(".api-info") is None

    async def discover(self, fetcher: Any) -> list[DiscoveredPage]:
        # Legacy adapters and frozen captures still have their original discovery contract.
        if self.legacy_discovery or not hasattr(fetcher, "fetch_docs_sitemap"):
            return await self.discover_legacy(fetcher)
        response, pages = await fetcher.fetch_docs_sitemap()
        retained: list[DiscoveredPage]
        retained, self.migrations, self.migration_holds = await fetcher.reconcile_docs_routes(
            self.previous_urls, pages
        )
        record = getattr(fetcher, "record_docs_publisher", None)
        if record is not None:
            record(response, migration_evidence(pages, self.migrations, self.migration_holds))
        return retained

    # Preserve one discovery boundary across authoritative and legacy paths.
    # pylint: disable-next=too-many-locals,too-many-branches,too-many-statements
    async def discover_legacy(self, fetcher: object) -> list[DiscoveredPage]:
        # F5 exposes its complete build route inventory in server-rendered data.
        # Read it before relying on the viewport, expansion timing or service cards.
        http_fetch = getattr(fetcher, "_http_fetch", None)
        if http_fetch is not None:
            response = await http_fetch(self.source_id, self.root_url)
            self.classify_page(response)
            routes = self.navigation_urls(response.html)
            if routes is None:
                soup = BeautifulSoup(response.html, "html.parser")
                bootstrap = sorted(
                    {
                        urljoin(self.root_url, str(a["href"]))
                        for a in soup.select('a[href*="/docs-v2/"]')
                        if len(urlsplit(str(a["href"])).path.strip("/").split("/")) > 2
                        and not str(a["href"]).startswith("/docs-v2/api")
                    }
                )
                for candidate in bootstrap[:3]:
                    try:
                        candidate = validate_source_url(self.source_id, candidate)
                        response = await http_fetch(self.source_id, candidate)
                        self.classify_page(response)
                    except ScrapeError:
                        continue
                    routes = self.navigation_urls(response.html)
                    if routes is not None:
                        break
            if routes is not None:
                record = getattr(fetcher, "record_navigation", None)
                if record is not None:
                    record(response, routes)
                return [DiscoveredPage(source_id=self.source_id, url=url) for url in routes]
        urls: set[str] = {self.root_url}
        failures: list[str] = []
        async with fetcher.browser_page() as page:  # type: ignore[attr-defined]
            await page.goto(self.root_url, wait_until="domcontentloaded")
            service_urls = await page.eval_on_selector_all(
                'a[href*="/docs-v2/"]', "els => [...new Set(els.map(e => e.href.split('#')[0]))]"
            )
            if not service_urls:
                raise ScrapeError("docs root navigation is empty")
            for service_url in service_urls:
                try:
                    service_url = validate_source_url(self.source_id, service_url)
                    urls.add(service_url)
                    await page.goto(service_url, wait_until="domcontentloaded")
                    for _ in range(20):
                        expanded = await page.evaluate(
                            """() => {
                          let clicked = 0;
                          [...document.querySelectorAll('button')]
                            .filter(b => /Navigation Menu/i.test(
                              b.textContent || b.getAttribute('aria-label') || ''))
                            .forEach(b => { b.click(); clicked += 1; });
                          [...document.querySelectorAll('[role="treeitem"][aria-expanded="false"]')]
                            .forEach(i => {
                              (i.querySelector(':scope > div') || i).click();
                              clicked += 1;
                            });
                          return clicked;
                        }"""
                        )
                        if not isinstance(expanded, int):
                            raise ScrapeError("invalid docs navigation expansion result")
                        if expanded == 0:
                            break
                        wait = getattr(page, "wait_for_timeout", None)
                        if wait is not None:
                            await wait(100)
                    else:
                        raise ScrapeError("docs navigation expansion did not converge")
                    links = await page.eval_on_selector_all(
                        '[role="tree"] a[href*="/docs-v2/"], main a[href*="/docs-v2/"]',
                        "els => [...new Set(els.map(e => e.href.split('#')[0]))]",
                    )
                    urls.update(validate_source_url(self.source_id, item) for item in links)
                    if not links:
                        urls.add(service_url)
                except Exception as error:  # pylint: disable=broad-exception-caught
                    failures.append(f"{service_url}: {type(error).__name__}")
        if failures:
            raise ScrapeError("incomplete docs navigation discovery: " + "; ".join(failures))
        try:
            spec_url = f"{self.root_url}/downloads/f5-distributed-cloud-open-api.zip"
            # Discovery owns this trusted, fixed URL rather than an extracted asset URL.
            response = await fetcher._http.get(  # type: ignore[attr-defined]  # pylint: disable=protected-access
                spec_url
            )
            response.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                for name in archive.namelist():
                    match = re.match(
                        r"docs-cloud-f5-com\..*\.schema\.(.+?)\.ves-swagger\.json$", name
                    )
                    if not match:
                        continue
                    schema = match.group(1).replace(".", "_")
                    urls.add(
                        f"{self.root_url}/platform/reference/api-ref/ves-io-schema-{schema}-api-create"
                    )
        except (OSError, zipfile.BadZipFile):
            pass
        return [DiscoveredPage(source_id=self.source_id, url=url) for url in sorted(urls)]

    @classmethod
    def navigation_urls(cls, html: str) -> list[str] | None:
        """Return the full authoritative route set, or use legacy HTML discovery."""
        soup = BeautifulSoup(html, "html.parser")
        node = soup.find("script", id="__NEXT_DATA__")
        if node is None:
            return None
        try:
            data = json.loads(node.get_text())
            props = data["props"]["pageProps"]
            if isinstance(props, dict) and "nav" not in props:
                return None  # The documentation landing page has recommendations only.
            nav = props["nav"]
        except (ValueError, KeyError, TypeError) as error:
            raise ScrapeError("invalid authoritative docs navigation data") from error
        if not isinstance(nav, list) or not nav or len(nav) > 20_000:
            raise ScrapeError("empty or oversized authoritative docs navigation")
        urls = {cls.root_url}
        for route in nav:
            if (
                not isinstance(route, str)
                or not route.startswith("/")
                or route.startswith("//")
                or any(char in route for char in "?#%\\")
                or any(part in {".", ".."} for part in route.split("/"))
            ):
                raise ScrapeError("invalid route in authoritative docs navigation")
            path = (
                route
                if route == "/docs-v2" or route.startswith("/docs-v2/")
                else "/docs-v2" + route
            )
            urls.add(validate_source_url(cls.source_id, "https://docs.cloud.f5.com" + path))
        return sorted(urls)

    def readiness_script(self) -> str | None:
        return "() => document.querySelector('main, article, .api-info') !== null"

    def classify_page(self, page: FetchResult) -> None:
        soup = BeautifulSoup(page.html, "html.parser")
        if is_migrated_docs_url(page.final_url):
            self._check_publisher_canonical(page, soup)
        text = soup.get_text(" ", strip=True).casefold()
        title = soup.title.get_text(" ", strip=True).casefold() if soup.title else ""
        if any(
            term in text[:2000] for term in ("sign in to your account", "authentication required")
        ):
            raise AuthenticationWallError(f"authentication wall: {page.final_url}")
        if page.status_code == 404 or any(term in title for term in ("404", "page not found")):
            raise NotFoundError(f"not found: {page.final_url}")
        if (
            "page not found" in text[:600]
            or "the page you requested could not be found" in text[:1200]
        ):
            raise NotFoundError(f"soft 404: {page.final_url}")

    @staticmethod
    def _check_publisher_canonical(page: FetchResult, soup: BeautifulSoup) -> None:
        links = soup.select('link[rel~="canonical"][href]')
        if len(links) != 1:
            raise ScrapeError("expected one canonical URL for migrated documentation")
        canonical = validate_migrated_docs_url(urljoin(page.final_url, str(links[0]["href"])))
        final = validate_migrated_docs_url(page.final_url)
        if canonical != final or (
            is_migrated_docs_url(page.url) and validate_migrated_docs_url(page.url) != final
        ):
            raise ScrapeError("migrated documentation canonical identity changed")

    async def rendered_html(self, playwright_page: object) -> str:
        return str(await playwright_page.content())  # type: ignore[attr-defined]

    def extract(self, page: FetchResult) -> ExtractedPage:
        soup = BeautifulSoup(page.html, "html.parser")
        migrated = is_migrated_docs_url(page.final_url)
        if migrated:
            self._check_publisher_canonical(page, soup)
        container = (
            (soup.select_one("main article") if migrated else soup.select_one(".api-info"))
            or soup.select_one("main")
            or soup.select_one("article")
        )
        if not isinstance(container, Tag):
            raise ValueError("no docs-cloud content container")
        clone = BeautifulSoup(str(container), "html.parser")
        _unwrap_authored_card_buttons(clone)
        for selector in (
            "nav",
            "header",
            "footer",
            '[role="tree"]',
            '[class*="find-in-page"]',
            '[id*="select-service"]',
            ".MuiGrid-grid-xs-3",
            "button",
            '[aria-label="On this page"]',
        ):
            for element in clone.select(selector):
                element.decompose()
        for text_node in clone.find_all(
            string=re.compile(r"^\s*Select Service\s*$", re.IGNORECASE)
        ):
            if text_node.parent:
                text_node.parent.decompose()
        selector = 'a[href*="/distributed-cloud/"]' if migrated else 'a[href*="/docs-v2/"]'
        links = [item for item in clone.select(selector) if item.get("href")]
        content_nodes = clone.select("p, ul, ol, table, pre, blockquote, h2, h3")
        text_without_links = clone.get_text(" ", strip=True)
        for link in links:
            text_without_links = text_without_links.replace(link.get_text(" ", strip=True), "")
        if len(links) >= 3 and len(content_nodes) < 5 and len(text_without_links.strip()) < 300:
            raise NavigationOnlyError(f"navigation-only page: {page.final_url}")
        candidate_links = [str(anchor["href"]) for anchor in clone.select("a[href]")]
        _unwrap_publisher_heading_links(clone)
        _lift_leading_code_figures(clone)
        return ExtractedPage(
            metadata=self.normalize_metadata(page, str(clone)),
            html=str(clone),
            candidate_links=candidate_links,
        )

    def normalize_metadata(self, page: FetchResult, html: str) -> PageMetadata:
        soup = BeautifulSoup(page.html, "html.parser")
        path = [
            item
            for item in urlsplit(page.final_url).path.split("/")
            if item
            and item
            not in ({"distributed-cloud"} if is_migrated_docs_url(page.final_url) else {"docs-v2"})
        ]
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", path[-1] if path else "index").strip("-")
        title_node = soup.select_one("main h1, article h1, h1")
        title = title_node.get_text(" ", strip=True) if title_node else ""
        if not title and soup.title:
            title = soup.title.get_text(" ", strip=True)
        description = soup.select_one('meta[name="description"], meta[property="og:description"]')
        description_value = description.get("content") if isinstance(description, Tag) else None
        text = soup.get_text(" ", strip=True)
        return PageMetadata(
            sourceId=self.source_id,
            title=title or slug.replace("-", " ").title(),
            slug=slug,
            url=page.final_url,
            category=path[0] if path else "documentation",
            subcategory=path[1] if len(path) > 1 else None,
            breadcrumb=[item.replace("-", " ").title() for item in path] or None,
            publication_date=self.parse_date(text, r"Published\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})"),
            modification_date=self.parse_date(
                text, r"Last modified\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})"
            ),
            description=str(description_value) if description_value is not None else None,
            tags=path[:2],
        )

    @staticmethod
    def parse_date(text: str, pattern: str) -> str | None:
        match = re.search(pattern, text, re.IGNORECASE)
        if not match:
            return None
        try:
            return datetime.strptime(match.group(1), "%B %d, %Y").date().isoformat()
        except ValueError:
            return None
