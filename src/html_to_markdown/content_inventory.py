"""Resumable private source capture, independent of publication admission.

SQLite commits each discovery event and captured article atomically. The exported
inventory and exception queue are receipts, never a publishable corpus.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx

from .adapters import ADAPTERS
from .adapters.community import (
    BASE,
    CATEGORIES,
    CATEGORY_PATHS,
    clean_html,
    first_post,
    topic_id,
    validate_topic,
)
from .adapters.docs_cloud import DocsCloudAdapter
from .capture_store import store_bytes
from .content_policy import _canonical, load_content_policy
from .curation import json_bytes, load_curation_policy
from .enrichment.analysis import sha
from .errors import AuthenticationWallError, ScrapeError
from .fetcher import Fetcher
from .known_candidates import discovery_time, prepare_known_candidates
from .models import DiscoveredPage, FetchResult, utc_now
from .private_storage import atomic_write
from .render import render_html, serialize_document
from .urls import (
    DOCS_SITEMAP,
    DOCS_SOURCE,
    stable_path,
    validate_migrated_docs_url,
    validate_source_url,
)


def atomic_private(path: Path, data: bytes) -> None:
    atomic_write(path, data)


class InventoryFetcher(Fetcher):
    def __init__(
        self,
        output: Path,
        database: sqlite3.Connection,
        *,
        capture_store: Path | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.output = output
        self.database = database
        self.capture_store = capture_store or output / ".capture-store"
        self.community_client.discovery_recorder = self.record_discovery
        self._http.event_hooks["response"].append(self.preserve_response)

    async def preserve_response(self, response: httpx.Response) -> None:
        if str(response.request.url) == DOCS_SITEMAP:
            return  # The bounded publisher reader preserves the sitemap once.
        await response.aread()
        body = response.content
        store_bytes(self.capture_store, self.output / "responses" / (sha(body) + ".body"), body)
        receipt = {
            "url": str(response.url),
            "status": response.status_code,
            "headers": dict(response.headers),
            "body_sha256": sha(body),
            "captured_at": utc_now(),
        }
        atomic_private(
            self.output / "responses" / (sha(json_bytes(receipt)) + ".json"), json_bytes(receipt)
        )

    @asynccontextmanager
    async def browser_page(self) -> AsyncIterator[Any]:
        async with super().browser_page() as page:
            try:
                yield page
            finally:
                try:
                    html = (await page.content()).encode()
                    store_bytes(
                        self.capture_store,
                        self.output / "browser-evidence" / (sha(html) + ".html"),
                        html,
                    )
                    receipt = {"url": page.url, "html_sha256": sha(html), "captured_at": utc_now()}
                    atomic_private(
                        self.output / "browser-evidence" / (sha(json_bytes(receipt)) + ".json"),
                        json_bytes(receipt),
                    )
                except Exception as failure:  # pylint: disable=broad-exception-caught
                    receipt = {"error_class": type(failure).__name__, "captured_at": utc_now()}
                    atomic_private(
                        self.output / "browser-evidence" / (sha(json_bytes(receipt)) + ".json"),
                        json_bytes(receipt),
                    )

    def record_discovery(
        self, *, source: str, origin: str, urls: list[str], complete: bool = False, **details: Any
    ) -> None:
        event = {
            "source": source,
            "origin": origin,
            "urls": urls,
            "complete": complete,
            "captured_at": utc_now(),
            **details,
        }
        with self.database:
            self.database.execute("INSERT INTO events(data) VALUES (?)", (json.dumps(event),))
            for url in urls:
                canonical = validate_source_url(source, url)
                existing = self.database.execute(
                    "SELECT data FROM documents WHERE url=?", (canonical,)
                ).fetchone()
                item = (
                    json.loads(existing[0])
                    if existing
                    else {
                        "identity": source + ":" + stable_path(source, canonical).as_posix(),
                        "sourceId": source,
                        "url": canonical,
                        "origins": [],
                        "discovered_at": utc_now(),
                        "disposition": "queued",
                        "reason": "capture_pending",
                    }
                )
                item["origins"] = sorted(set(item["origins"]) | {origin})
                self.database.execute(
                    "INSERT OR REPLACE INTO documents VALUES (?,?)", (canonical, json.dumps(item))
                )

    def record_docs_publisher(self, response: FetchResult, evidence: dict[str, Any]) -> None:
        data = response.html.encode()
        relative = "discovery/" + sha(data) + ".xml"
        atomic_private(self.output / relative, data)
        self.record_discovery(
            source=DOCS_SOURCE,
            origin=response.final_url,
            urls=[],
            complete=True,
            source_sitemap_path=relative,
            source_sitemap_sha256=sha(data),
            **evidence,
        )

    def apply_docs_migration(self, adapter: DocsCloudAdapter) -> None:
        with self.database:
            for url, target in adapter.migrations.items():
                item = self._docs_route(url)
                item["publisher_url"] = target
                self._save_docs_route(item)
            for url, reason in adapter.migration_holds.items():
                item = self._docs_route(url)
                item.update(migration_held=True, disposition="capture_error", reason=reason)
                self._save_docs_route(item)

    def _docs_route(self, url: str) -> dict[str, Any]:
        row = self.database.execute("SELECT data FROM documents WHERE url=?", (url,)).fetchone()
        if row is None:
            raise ScrapeError("publisher migration references an unknown inventory route")
        item: dict[str, Any] = json.loads(row[0])
        return item

    def _save_docs_route(self, item: dict[str, Any]) -> None:
        self.database.execute(
            "UPDATE documents SET data=? WHERE url=?", (json.dumps(item), item["url"])
        )

    def record_navigation(self, response: FetchResult, routes: list[str]) -> None:
        data = response.html.encode()
        relative = "discovery/" + sha(data) + ".html"
        atomic_private(self.output / relative, data)
        self.record_discovery(
            source="docs-cloud-f5-com",
            origin=response.final_url,
            urls=routes,
            complete=True,
            source_html_path=relative,
            source_html_sha256=sha(data),
        )


def _documents(database: sqlite3.Connection) -> list[dict[str, Any]]:
    return [
        json.loads(row[0]) for row in database.execute("SELECT data FROM documents ORDER BY url")
    ]


def verify_capture(output: Path, item: dict[str, Any]) -> None:
    """Never resume or review bytes that have drifted from their capture receipt."""
    if published := item.get("published_path"):
        path = Path(published)
        expected = (
            Path("articles/content")
            / item["sourceId"]
            / stable_path(item["sourceId"], item["url"])
            / "index.md"
        )
        if (
            path.is_absolute()
            or ".." in path.parts
            or path != expected
            or any((output / parent).is_symlink() for parent in [path, *path.parents])
        ):
            raise ValueError("unsafe or mismatched capture publication path")
    pairs = [
        (item.get("source_html_path"), item.get("source_html_sha256")),
        (item.get("article_path"), item.get("article_sha256")),
    ]
    pairs.extend((media.get("path"), media.get("sha256")) for media in item.get("media", []))
    for relative, digest in pairs:
        if relative is None or digest is None:
            continue
        path = Path(relative)
        if (
            path.is_absolute()
            or ".." in path.parts
            or any((output / parent).is_symlink() for parent in [path, *path.parents])
        ):
            raise ValueError("unsafe capture receipt path")
        if not (output / path).is_file() or sha((output / path).read_bytes()) != digest:
            raise ValueError("capture receipt digest mismatch")


def _immutable_route_excluded(url: str) -> bool:
    """Reviewed content omissions need current admission, not URL-only reuse."""
    canonical = _canonical(url)
    policy = load_content_policy()
    families = [_canonical(value) for value in policy.raw["exclusions"]]
    topics = load_curation_policy().topics
    exact = {_canonical(value) for topic in topics for value in topic["retired_urls"]}
    families.extend(
        _canonical(value)
        for topic in topics
        for value in topic.get("retired_documentation_urls", [])
    )
    return canonical in exact or any(
        canonical == family or canonical.startswith(family + "/") for family in families
    )


def _reconcile_capture_dispositions(output: Path, database: sqlite3.Connection) -> None:
    """Preserve old records before correcting completed inventory eligibility."""
    for url, raw in database.execute("SELECT url,data FROM documents ORDER BY url").fetchall():
        item = json.loads(raw)
        if not item.get("capture_complete") or item["disposition"] not in {
            "queued",
            "policy_excluded",
        }:
            continue
        excluded = _immutable_route_excluded(url) or _immutable_route_excluded(
            item.get("final_url", url)
        )
        disposition = "policy_excluded" if excluded else "queued"
        reason = "exact_retired_route_policy" if excluded else "admission_review_required"
        if item["disposition"] == disposition and item["reason"] == reason:
            continue
        previous = raw.encode()
        atomic_private(output / "inventory-history" / (sha(previous) + ".json"), previous)
        item.update(disposition=disposition, reason=reason)
        with database:
            database.execute("UPDATE documents SET data=? WHERE url=?", (json.dumps(item), url))


async def _community_discovery(fetcher: InventoryFetcher) -> list[DiscoveredPage]:
    client = fetcher.community_client
    listings: dict[int, Any] = {}
    for identifier, slug in CATEGORY_PATHS.items():
        listings.update(
            await client.listing(f"{BASE}/c/articles/{slug}/{identifier}.json", identifier)
        )
    tagged = await client.listing(f"{BASE}/tag/f5-distributed-cloud.json")
    tag_articles = {key for key, value in tagged.items() if value["category_id"] in CATEGORIES}
    if tag_articles - listings.keys():
        raise ValueError("tag articles absent from exhausted category enumeration")
    sitemap = await client.sitemap_ids()
    fetcher.record_discovery(
        source="community-f5-com",
        origin=f"{BASE}/sitemap.xml",
        urls=[f"{BASE}/t/{key}" for key in sorted(listings.keys() & sitemap)],
        complete=True,
        sitemap_topic_count=len(sitemap),
        listing_missing_sitemap=sorted(listings.keys() - sitemap),
    )
    return [
        DiscoveredPage(source_id="community-f5-com", url=f"{BASE}/t/{key}")
        for key in sorted(listings)
    ]


# Preserve all stage evidence and checks in one transaction.
# pylint: disable-next=too-many-locals
async def _capture(fetcher: InventoryFetcher, item: dict[str, Any]) -> dict[str, Any]:
    adapter = ADAPTERS[item["sourceId"]]()
    result = dict(item)
    try:
        target = item.get("publisher_url", item["url"])
        fetched = await fetcher.fetch(adapter, target)
        if "publisher_url" in item and validate_migrated_docs_url(fetched.final_url) != target:
            raise ScrapeError("verified migration destination changed during capture")
        data = fetched.html.encode()
        relative = "captures/" + sha(data) + ".html"
        store_bytes(fetcher.capture_store, fetcher.output / relative, data)
        result.update(
            source_html_path=relative,
            source_html_sha256=sha(data),
            captured_at=utc_now(),
            http_status=fetched.status_code,
            final_url=fetched.final_url,
        )
        if adapter.source_id == "community-f5-com":
            value = validate_topic(json.loads(fetched.html), topic_id(item["url"]))
            html = clean_html(value)
            metadata = adapter.normalize_metadata(fetched, html)
            result["first_post_updated_at"] = first_post(value)["updated_at"]
        else:
            extracted = adapter.extract(fetched)
            html, metadata = extracted.html, extracted.metadata
        rendered = render_html(html, fetched.final_url)
        metadata.url = item["url"]
        metadata.canonical_url = fetched.final_url
        article = (
            Path("articles/content")
            / adapter.source_id
            / stable_path(adapter.source_id, item["url"])
            / "index.md"
        )
        media: list[dict[str, Any]] = []
        result["media"] = media
        for asset in rendered.assets:
            data, media_type = await fetcher.fetch_asset(asset.url)
            digest = sha(data)
            asset_path = article.parent / "assets" / digest
            store_bytes(fetcher.capture_store, fetcher.output / asset_path, data)
            rendered.body = rendered.body.replace(asset.placeholder, "assets/" + digest)
            media.append(
                {
                    "url": asset.url,
                    "sha256": digest,
                    "path": asset_path.as_posix(),
                    "media_type": media_type,
                }
            )
        data = serialize_document(metadata, rendered.body).encode()
        extracted_path = Path("extractions") / sha(data) / "index.md"
        store_bytes(fetcher.capture_store, fetcher.output / extracted_path, data)
        excluded = _immutable_route_excluded(item["url"]) or _immutable_route_excluded(
            fetched.final_url
        )
        result.update(
            article_path=extracted_path.as_posix(),
            published_path=article.as_posix(),
            article_sha256=sha(data),
            metadata=metadata.model_dump(by_alias=True),
            source_published_at=metadata.publication_date,
            source_modified_at=metadata.modification_date,
            disposition="policy_excluded" if excluded else "queued",
            reason="exact_retired_route_policy" if excluded else "admission_review_required",
            capture_complete=True,
        )
    except Exception as failure:  # pylint: disable=broad-exception-caught
        error = {"type": type(failure).__name__, "message": str(failure), "at": utc_now()}
        atomic_private(fetcher.output / "errors" / (sha(item["url"]) + ".json"), json_bytes(error))
        result.update(
            disposition="access_queue"
            if isinstance(failure, AuthenticationWallError)
            else "capture_error",
            reason=type(failure).__name__,
            capture_complete=False,
        )
    return result


def _report(
    output: Path, database: sqlite3.Connection, binding: dict[str, Any], phases: dict[str, Any]
) -> dict[str, Any]:
    documents = _documents(database)
    report = {
        "schema_version": 1,
        "binding": binding,
        "ended_at": utc_now(),
        "sources": phases,
        "documents": documents,
        "completeness": {
            "enumeration": all(
                value.get("enumeration_complete", False) for value in phases.values()
            ),
            "capture": all(item.get("capture_complete", False) for item in documents),
            "review": bool(documents)
            and all(item["disposition"] == "policy_excluded" for item in documents),
            "publication": False,
        },
    }
    report["counts"] = {
        state: sum(item["disposition"] == state for item in documents)
        for state in ("queued", "policy_excluded", "capture_error", "access_queue")
    }
    atomic_private(output / "inventory.json", json_bytes(report))
    # No article title, content, identifying value, OCR, or transport diagnostics.
    safe = [
        {
            key: item[key]
            for key in ("identity", "sourceId", "url", "disposition", "reason", "discovered_at")
        }
        for item in documents
        if item["disposition"] != "policy_excluded"
    ]
    atomic_private(
        output / "review-queue.json",
        json_bytes(
            {
                "schema_version": 1,
                "documents": safe,
                "completeness": report["completeness"],
                "counts": report["counts"],
            }
        ),
    )
    return report


def _seed_known_candidates(
    fetcher: InventoryFetcher, source: str, documents: list[dict[str, Any]], pin: str | None
) -> None:
    retained = [item for item in documents if item["sourceId"] == source]
    if not retained:
        return
    fetcher.record_discovery(
        source=source,
        origin="previous_inventory",
        urls=[item["url"] for item in retained],
        complete=True,
        known_candidates_sha256=pin,
    )
    database = fetcher.database
    for prior in retained:
        row = database.execute("SELECT data FROM documents WHERE url=?", (prior["url"],)).fetchone()
        item = json.loads(row[0])
        discovered = discovery_time(prior["discovered_at"])
        current = discovery_time(item.get("discovered_at"))
        if discovered and (current is None or discovered < current):
            item["discovered_at"] = prior["discovered_at"]
            with database:
                database.execute(
                    "UPDATE documents SET data=? WHERE url=?", (json.dumps(item), prior["url"])
                )


async def _enumerate_source(
    fetcher: InventoryFetcher, name: str, *, full: bool, legacy_docs: bool
) -> dict[str, Any]:
    try:
        adapter = ADAPTERS[name]()
        if isinstance(adapter, DocsCloudAdapter):
            adapter.legacy_discovery = legacy_docs
            adapter.previous_urls = {
                item["url"]
                for item in _documents(fetcher.database)
                if item["sourceId"] == DOCS_SOURCE
            }
        pages = (
            await _community_discovery(fetcher)
            if name == "community-f5-com"
            else await adapter.discover(fetcher)
        )
        if isinstance(adapter, DocsCloudAdapter):
            fetcher.apply_docs_migration(adapter)
        fetcher.record_discovery(
            source=name,
            origin="authoritative_enumeration",
            urls=[page.url for page in pages],
            complete=True,
        )
        phase = {
            "enumeration_complete": True,
            "full": full,
            "completed_at": utc_now(),
        }
    except Exception as failure:  # pylint: disable=broad-exception-caught
        phase = {
            "enumeration_complete": False,
            "full": full,
            "error_class": type(failure).__name__,
        }
        atomic_private(
            fetcher.output / "errors" / (name + "-discovery.json"),
            json_bytes({"error": str(failure)}),
        )
    return phase


# Preserve all stage evidence and checks in one transaction.
# pylint: disable-next=too-many-arguments,too-many-locals
async def collect_content(
    output: Path,
    *,
    source: str = "all",
    previous_manifest: Path | None = None,
    known_candidates: Path | None = None,
    resume: bool = False,
    full: bool = False,
    concurrency: int = 4,
    retries: int = 3,
    timeout: float = 30,
    capture_store: Path | None = None,
) -> dict[str, Any]:
    if source != "all" and source not in ADAPTERS:
        raise ValueError("unknown source")
    if not 1 <= concurrency <= 20:
        raise ValueError("concurrency must be between 1 and 20")
    previous_bytes = previous_manifest.read_bytes() if previous_manifest else b"{}"
    previous = json.loads(previous_bytes)
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    binding_path = output / "capture-binding.json"
    saved = None
    if binding_path.exists():
        if not resume:
            raise ValueError("existing capture requires --resume or a fresh output directory")
        saved = json.loads(binding_path.read_bytes())
    elif resume:
        raise ValueError("resume requires an existing capture binding")
    known_pin, known_documents = prepare_known_candidates(
        output,
        source,
        known_candidates,
        resume=resume,
        expected=saved["request"].get("known_candidates_sha256") if saved else None,
    )
    binding = {"source": source, "full": full, "previous_manifest_sha256": sha(previous_bytes)}
    if source in {"all", DOCS_SOURCE} and (saved is None or "docs_publisher" in saved["request"]):
        binding["docs_publisher"] = "distributed-cloud/1"
    if known_pin:
        binding["known_candidates_sha256"] = known_pin
    if saved:
        if saved["request"] != binding:
            raise ValueError("resume binding does not match captured source/baseline/full mode")
    else:
        atomic_private(binding_path, json_bytes({"request": binding, "started_at": utc_now()}))
    database = sqlite3.connect(output / "inventory.sqlite")
    database.executescript(
        "CREATE TABLE IF NOT EXISTS documents(url TEXT PRIMARY KEY,data TEXT NOT NULL);"
        "CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,data TEXT NOT NULL);"
        "CREATE TABLE IF NOT EXISTS phases(source TEXT PRIMARY KEY,data TEXT NOT NULL);"
    )
    phases = {
        row[0]: json.loads(row[1]) for row in database.execute("SELECT source,data FROM phases")
    }
    sources = sorted(ADAPTERS) if source == "all" else [source]
    for name in sources:
        phases.setdefault(name, {"enumeration_complete": False, "full": full})
    try:
        async with InventoryFetcher(
            output, database, timeout=timeout, retries=retries, capture_store=capture_store
        ) as fetcher:
            for item in _documents(database):
                verify_capture(output, item)
            _reconcile_capture_dispositions(output, database)
            for name in sources:
                _seed_known_candidates(fetcher, name, known_documents, known_pin)
                urls = [
                    item["url"]
                    for item in previous.get("documents", [])
                    if item["sourceId"] == name
                ]
                urls += [
                    item["url"]
                    for item in previous.get(
                        "aliases", previous.get("enrichment", {}).get("aliases", [])
                    )
                    if item["path"].startswith("content/" + name + "/")
                ]
                fetcher.record_discovery(
                    source=name, origin="previous_publication", urls=urls, complete=True
                )
                if phases[name]["enumeration_complete"]:
                    continue
                phases[name] = await _enumerate_source(
                    fetcher, name, full=full, legacy_docs="docs_publisher" not in binding
                )
                with database:
                    database.execute(
                        "INSERT OR REPLACE INTO phases VALUES (?,?)",
                        (name, json.dumps(phases[name])),
                    )
                _report(output, database, binding, phases)
            semaphore = asyncio.Semaphore(concurrency)

            async def capture(item: dict[str, Any]) -> None:
                if item.get("capture_complete") or item.get("migration_held"):
                    return
                async with semaphore:
                    result = await _capture(fetcher, item)
                    with database:
                        database.execute(
                            "INSERT OR REPLACE INTO documents VALUES (?,?)",
                            (item["url"], json.dumps(result)),
                        )

            await asyncio.gather(*(capture(item) for item in _documents(database)))
    finally:
        report = _report(output, database, binding, phases)
        database.close()
    return report


def repair_captured_extraction(output: Path) -> dict[str, Any]:
    """Re-render captured source bytes offline, preserving previous extracted files."""
    database = sqlite3.connect(output / "inventory.sqlite")
    repaired = []
    try:
        for item in _documents(database):
            if not item.get("capture_complete"):
                continue
            verify_capture(output, item)
            adapter = ADAPTERS[item["sourceId"]]()
            fetched = FetchResult(
                url=item["url"],
                final_url=item["final_url"],
                status_code=item["http_status"],
                html=(output / item["source_html_path"]).read_text(),
            )
            if item["sourceId"] == "community-f5-com":
                value = validate_topic(json.loads(fetched.html), topic_id(item["url"]))
                html = clean_html(value)
                metadata = adapter.normalize_metadata(fetched, html)
            else:
                extracted = adapter.extract(fetched)
                html, metadata = extracted.html, extracted.metadata
            metadata.url = item["url"]
            metadata.canonical_url = item["final_url"]
            rendered = render_html(html, item["final_url"])
            media = {entry["url"]: entry for entry in item["media"]}
            for asset in rendered.assets:
                if asset.url not in media:
                    raise ValueError("repaired extraction introduced an uncaptured asset")
                rendered.body = rendered.body.replace(
                    asset.placeholder, "assets/" + Path(media[asset.url]["path"]).name
                )
            data = serialize_document(metadata, rendered.body).encode()
            if sha(data) == item["article_sha256"]:
                continue
            old = output / item["article_path"]
            atomic_private(
                output / "extraction-history" / (item["article_sha256"] + ".md"), old.read_bytes()
            )
            extracted_path = Path("extractions") / sha(data) / "index.md"
            atomic_private(output / extracted_path, data)
            item.update(
                published_path=item.get("published_path", item["article_path"]),
                article_path=extracted_path.as_posix(),
                article_sha256=sha(data),
                metadata=metadata.model_dump(by_alias=True),
                extraction_repaired=True,
            )
            with database:
                database.execute(
                    "UPDATE documents SET data=? WHERE url=?", (json.dumps(item), item["url"])
                )
            repaired.append(item["identity"])
        inventory = json.loads((output / "inventory.json").read_bytes())
        inventory["documents"] = _documents(database)
        inventory["extraction_repairs"] = sorted(
            set(inventory.get("extraction_repairs", [])) | set(repaired)
        )
        atomic_private(output / "inventory.json", json_bytes(inventory))
    finally:
        database.close()
    return {"repaired": repaired}
