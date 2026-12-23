"""Migrated publisher discovery and capture keep the legacy source identity."""

import json
from pathlib import Path

import httpx
import pytest

from html_to_markdown.adapters.docs_cloud import DocsCloudAdapter
from html_to_markdown.content_inventory import collect_content
from html_to_markdown.docs_publisher import reconcile_routes, sitemap_pages
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.errors import AllowlistError, ScrapeError
from html_to_markdown.models import FetchResult
from html_to_markdown.urls import (
    DOCS_SOURCE,
    MIGRATED_DOCS_ROOT,
    stable_path,
    validate_asset_url,
    validate_source_url,
)

LEGACY = "https://docs.cloud.f5.com/docs-v2/platform/concepts/system-overview"
PUBLISHER = MIGRATED_DOCS_ROOT + "/ves-concepts/system-overview"
OTHER_PRODUCT = "https://docs.f5.com/bigip/technical-guide"


def sitemap(*urls: str) -> bytes:
    locations = "".join(f"<url><loc>{url}</loc></url>" for url in urls)
    return (
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + locations + "</urlset>"
    ).encode()


@pytest.mark.parametrize(
    "url",
    [
        OTHER_PRODUCT,
        MIGRATED_DOCS_ROOT + "-other/guide",
        MIGRATED_DOCS_ROOT + "/%2e%2e/bigip",
        MIGRATED_DOCS_ROOT + "/../bigip",
        MIGRATED_DOCS_ROOT + "//guide",
        MIGRATED_DOCS_ROOT + "/guide?other=1",
        "https://some-user@docs.f5.com/distributed-cloud/guide",
        "https://docs.f5.com:444/distributed-cloud/guide",
    ],
)
def test_current_url_and_asset_boundaries(url: str) -> None:
    with pytest.raises(AllowlistError):
        validate_source_url(DOCS_SOURCE, url)
    with pytest.raises(AllowlistError):
        validate_asset_url(url)


def test_sitemap_scopes_products_and_preserves_historical_paths() -> None:
    pages = sitemap_pages(
        sitemap(MIGRATED_DOCS_ROOT + "/", PUBLISHER + "/", PUBLISHER, OTHER_PRODUCT)
    )
    assert [page.url for page in pages] == [MIGRATED_DOCS_ROOT, PUBLISHER]
    assert stable_path(DOCS_SOURCE, LEGACY).as_posix() == "platform/concepts/system-overview"
    assert stable_path(DOCS_SOURCE, PUBLISHER + "/").as_posix() == "ves-concepts/system-overview"
    assert validate_asset_url(PUBLISHER + "/images/image1.png").endswith("/images/image1.png")
    with pytest.raises(ScrapeError, match="incomplete"):
        sitemap_pages(sitemap(OTHER_PRODUCT))
    with pytest.raises(ScrapeError, match="path collision"):
        sitemap_pages(sitemap(MIGRATED_DOCS_ROOT, MIGRATED_DOCS_ROOT + "/index"))


def test_current_extractor_requires_the_exact_publisher_canonical() -> None:
    adapter = DocsCloudAdapter()
    for target in (OTHER_PRODUCT, MIGRATED_DOCS_ROOT + "/unrelated"):
        page = FetchResult(
            url=PUBLISHER,
            final_url=PUBLISHER + "/",
            status_code=200,
            html=f'<link rel="canonical" href="{target}"><main><h1>System Overview</h1></main>',
        )
        with pytest.raises((AllowlistError, ScrapeError)):
            adapter.extract(page)


@pytest.mark.asyncio
async def test_two_legacy_redirects_do_not_claim_one_current_article() -> None:
    second = LEGACY.replace("/platform/", "/legacy/")
    eligible = sitemap_pages(sitemap(MIGRATED_DOCS_ROOT, PUBLISHER))

    def redirect(_: httpx.Request) -> httpx.Response:
        return httpx.Response(301, headers={"Location": PUBLISHER})

    async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
        pages, mappings, holds = await reconcile_routes(client, {LEGACY, second}, eligible)
    assert not mappings
    assert holds == {
        LEGACY: "publisher_migration_identity_conflict",
        second: "publisher_migration_identity_conflict",
    }
    assert [page.url for page in pages] == [MIGRATED_DOCS_ROOT]


@pytest.mark.asyncio
async def test_new_inventory_captures_verified_redirect_under_legacy_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append((request.method, url))
        if url.endswith("/sitemap.xml"):
            return httpx.Response(
                200, content=sitemap(MIGRATED_DOCS_ROOT + "/", PUBLISHER + "/", OTHER_PRODUCT)
            )
        if request.method == "HEAD" and url == LEGACY:
            return httpx.Response(301, headers={"Location": PUBLISHER})
        assert request.method == "GET" and url in {MIGRATED_DOCS_ROOT + "/", PUBLISHER + "/"}
        return httpx.Response(
            200,
            text=f'<link rel="canonical" href="{url}"><main><article><h1>System Overview</h1>'
            "<p>Public technical guidance for a Distributed Cloud site.</p></article></main>",
        )

    original_client = httpx.AsyncClient

    def client(**options: object) -> httpx.AsyncClient:
        return original_client(transport=httpx.MockTransport(respond), **options)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    baseline = tmp_path / "previous.json"
    baseline.write_text(json.dumps({"documents": [{"sourceId": DOCS_SOURCE, "url": LEGACY}]}))
    capture = tmp_path / "capture"
    report = await collect_content(capture, source=DOCS_SOURCE, previous_manifest=baseline)
    rows = {row["url"]: row for row in report["documents"]}
    assert set(rows) == {LEGACY, MIGRATED_DOCS_ROOT}
    old = rows[LEGACY]
    assert old["publisher_url"] == PUBLISHER
    assert old["final_url"] == PUBLISHER + "/"
    assert old["identity"] == DOCS_SOURCE + ":platform/concepts/system-overview"
    assert old["published_path"].endswith("/platform/concepts/system-overview/index.md")
    assert old["capture_complete"] and old["disposition"] == "queued"
    assert ("GET", PUBLISHER + "/") in calls and ("GET", LEGACY) not in calls
    before = list(calls)
    resumed = await collect_content(
        capture, source=DOCS_SOURCE, previous_manifest=baseline, resume=True
    )
    assert resumed["documents"] == report["documents"] and calls == before


@pytest.mark.asyncio
async def test_frozen_legacy_binding_resumes_with_legacy_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = []

    async def legacy(self: DocsCloudAdapter, fetcher: object):
        called.append(self.legacy_discovery)
        return []

    monkeypatch.setattr(DocsCloudAdapter, "discover_legacy", legacy)
    binding = {"source": DOCS_SOURCE, "full": False, "previous_manifest_sha256": sha(b"{}")}
    stored = tmp_path / "capture-binding.json"
    stored.write_text(json.dumps({"request": binding, "started_at": "2026-11-30T00:00:00Z"}))
    before = stored.read_bytes()
    report = await collect_content(tmp_path, source=DOCS_SOURCE, resume=True)
    assert called == [True]
    assert report["binding"] == binding and stored.read_bytes() == before
