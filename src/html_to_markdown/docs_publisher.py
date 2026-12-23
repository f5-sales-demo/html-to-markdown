"""Discover and reconcile the migrated F5 Distributed Cloud publisher."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any
from urllib.parse import urljoin

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .errors import AllowlistError, ScrapeError
from .models import DiscoveredPage, FetchResult
from .urls import (
    DOCS_SITEMAP,
    DOCS_SOURCE,
    MIGRATED_DOCS_ROOT,
    SOURCE_ROOTS,
    is_migrated_docs_url,
    migrated_docs_redirect,
    stable_path,
    validate_migrated_docs_url,
    validate_source_url,
)

_XML = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
_MAX_SITEMAP_BYTES = 16 * 1024 * 1024


def sitemap_pages(data: bytes) -> list[DiscoveredPage]:
    """Read publisher routes. Ignore sitemap entries for other F5 products."""
    if len(data) > _MAX_SITEMAP_BYTES:
        raise ScrapeError("Distributed Cloud sitemap is oversized")
    try:
        root = ElementTree.fromstring(data)
    except (ElementTree.ParseError, DefusedXmlException) as error:
        raise ScrapeError("invalid Distributed Cloud sitemap") from error
    if root.tag != _XML + "urlset":
        raise ScrapeError("expected the publisher URL sitemap")
    pages: dict[str, DiscoveredPage] = {}
    for entry in root.findall(_XML + "url"):
        location = entry.findtext(_XML + "loc", "").strip()
        if not is_migrated_docs_url(location):
            continue
        url = validate_migrated_docs_url(location)
        pages[url] = DiscoveredPage(
            source_id=DOCS_SOURCE, url=url, source_last_modified=entry.findtext(_XML + "lastmod")
        )
    if MIGRATED_DOCS_ROOT not in pages or len(pages) < 2:
        raise ScrapeError("Distributed Cloud sitemap is incomplete")
    if len({stable_path(DOCS_SOURCE, url) for url in pages}) != len(pages):
        raise ScrapeError("Distributed Cloud sitemap has a publication path collision")
    return [pages[url] for url in sorted(pages)]


async def publisher_sitemap(client: httpx.AsyncClient) -> tuple[FetchResult, list[DiscoveredPage]]:
    async with client.stream("GET", DOCS_SITEMAP, follow_redirects=False) as response:
        if response.status_code != 200 or str(response.url) != DOCS_SITEMAP:
            raise ScrapeError("Distributed Cloud sitemap is unavailable or redirected")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > _MAX_SITEMAP_BYTES:
                raise ScrapeError("Distributed Cloud sitemap is oversized")
    return FetchResult(
        url=DOCS_SITEMAP, final_url=DOCS_SITEMAP, status_code=200, html=body.decode("utf-8")
    ), sitemap_pages(bytes(body))


async def _legacy_redirect(
    client: httpx.AsyncClient, legacy: str, eligible: set[str], semaphore: asyncio.Semaphore
) -> tuple[str, str | None, str | None]:
    """Accept a permanent publisher redirect only when it targets the exact route inventory."""
    try:
        async with semaphore:
            response = await client.head(legacy, follow_redirects=False)
        if response.status_code == 200:
            return legacy, None, None
        if response.status_code not in {301, 308} or not response.headers.get("location"):
            return legacy, None, "publisher_migration_route_unverified"
        destination = validate_migrated_docs_url(urljoin(legacy, response.headers["location"]))
        if destination in eligible and migrated_docs_redirect(legacy, destination):
            return legacy, destination, None
    except (AllowlistError, httpx.HTTPError, ValueError):
        pass
    return legacy, None, "publisher_migration_route_unverified"


async def _publisher_claims(
    client: httpx.AsyncClient, saved: set[str], eligible: set[str]
) -> tuple[dict[str, list[str]], dict[str, str]]:
    legacy_root = SOURCE_ROOTS[DOCS_SOURCE]
    old = sorted(url for url in saved if url == legacy_root or url.startswith(legacy_root + "/"))
    semaphore = asyncio.Semaphore(8)
    claims: dict[str, list[str]] = defaultdict(list)
    holds = {}
    for original, destination, error in await asyncio.gather(
        *(_legacy_redirect(client, url, eligible, semaphore) for url in old)
    ):
        if destination:
            claims[destination].append(original)
        if error:
            holds[original] = error

    return claims, holds


async def reconcile_routes(
    client: httpx.AsyncClient, previous: set[str], pages: list[DiscoveredPage]
) -> tuple[list[DiscoveredPage], dict[str, str], dict[str, str]]:
    """Reuse prior article URLs and paths when a unique migrated destination is proven."""
    migrated = {page.url: page for page in pages}
    saved = {validate_source_url(DOCS_SOURCE, url) for url in previous}
    claims, holds = await _publisher_claims(client, saved, set(migrated))

    identities = {}
    previous_paths: dict[object, set[str]] = defaultdict(set)
    for url in saved:
        previous_paths[stable_path(DOCS_SOURCE, url)].add(url)
    retained = []
    for url, page in migrated.items():
        owners = set(claims.get(url, []))
        conflicts = previous_paths[stable_path(DOCS_SOURCE, url)] - {url} - owners
        holds.update(dict.fromkeys(conflicts, "publisher_migration_path_conflict"))
        owners.update(conflicts)
        if owners:
            if len(owners) != 1 or url in saved or owners & holds.keys():
                for owner in owners:
                    holds.setdefault(owner, "publisher_migration_identity_conflict")
            else:
                (owner,) = owners
                identities[owner] = url
        elif url not in holds:
            retained.append(page)
    return retained, identities, holds


def migration_evidence(
    pages: list[DiscoveredPage], redirects: dict[str, str], holds: dict[str, str]
) -> dict[str, Any]:
    return {
        "publisher": MIGRATED_DOCS_ROOT,
        "routes": [page.url for page in pages],
        "redirects": redirects,
        "holds": holds,
    }
