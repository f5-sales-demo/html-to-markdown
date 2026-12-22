"""URL boundaries and deterministic output paths."""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from .errors import AllowlistError

SOURCE_ROOTS = {
    "community-f5-com": "https://community.f5.com",
    "docs-cloud-f5-com": "https://docs.cloud.f5.com/docs-v2",
    "my-f5-com": "https://my.f5.com/manage/s",
    "www-f5-com": "https://www.f5.com/products/distributed-cloud-services",
}

# These publisher-declared identities already occur in independently reviewed inputs.
# They are valid publication metadata only; discovery stays on SOURCE_ROOTS.
_DOCS_CANONICAL_ALIASES = {
    "https://docs.cloud.f5.com/docs-v2/bot-defense/how-tos/device-intelligence": (
        "https://docs.f5.com/distributed-cloud/how-to/device-intel/device-intelligence"
    ),
    "https://docs.cloud.f5.com/docs-v2/reference/api-ref": (
        "https://docs.f5.com/distributed-cloud/reference/api-ref"
    ),
}

WWW_F5_SOLUTION_URLS = frozenset(
    {
        "https://www.f5.com/solutions/web-app-and-api-protection",
        "https://www.f5.com/solutions/use-cases/multi-cloud-networking",
        "https://www.f5.com/solutions/use-cases/hybrid-multicloud-application-delivery",
    }
)

ASSET_HOSTS = frozenset(
    {
        "community.f5.com",
        "d20hrnpixdzcsd.cloudfront.net",
        "assets-devcentralsbx-f5-prod-us.s3.dualstack.us-west-2.amazonaws.com",
        "docs.cloud.f5.com",
        "my.f5.com",
        "cdn.f5.com",
        "cdn.studio.f5.com",
        "techdocs.f5.com",
        "f5.file.force.com",
    }
)


SCOPED_ASSET_PATHS = {
    "a.slack-edge.com": r"/production-standard-emoji-assets/14\.0/apple-medium/[0-9a-f-]+@2x\.png",
    "www.enzoic.com": r"/wp-content/uploads/[A-Za-z0-9_-]+\.png",
}


def canonicalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    netloc = host if port in {None, 443} else f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    return urlunsplit((scheme, netloc, quote(path, safe="/%:@-._~"), query, ""))


def validate_source_url(source_id: str, url: str) -> str:
    if source_id not in SOURCE_ROOTS:
        raise AllowlistError(f"unknown source: {source_id}")
    raw = urlsplit(url.strip())
    canonical = canonicalize_url(url)
    root = urlsplit(SOURCE_ROOTS[source_id])
    value = urlsplit(canonical)
    root_path = root.path.rstrip("/")
    if value.scheme != "https" or value.hostname != root.hostname:
        raise AllowlistError(f"URL is outside {source_id}: {url}")
    if source_id == "community-f5-com":
        if raw.netloc != "community.f5.com" or value.query or unquote(value.path) != value.path:
            raise AllowlistError("community URL has forbidden host, encoding or query")
        match = re.fullmatch(r"/t/(?:[A-Za-z0-9_-]+/)?([1-9][0-9]*)", value.path)
        if not match:
            raise AllowlistError("community URL is not a topic first post")
        return f"https://community.f5.com/t/{match.group(1)}"
    if source_id == "www-f5-com":
        if (
            raw.netloc.lower() != root.hostname
            or value.query
            or unquote(value.path) != value.path
            or any(segment in {".", ".."} for segment in value.path.split("/"))
        ):
            raise AllowlistError(f"URL is outside {source_id}: {url}")
        # Discovery eligibility is broader than reviewed publication eligibility.
        # Solution candidates still require document-specific relevance admission.
        if value.path in {"/ai", "/resources", "/resources/reports"} or value.path.startswith(
            (
                "/solutions/",
                "/industries/",
                "/resources/articles/",
                "/resources/reports/",
                "/resources/solution-guides/",
                "/go/ebook/",
                "/go/report/",
            )
        ):
            return canonical
    if value.path != root_path and not value.path.startswith(f"{root_path}/"):
        raise AllowlistError(f"URL path is outside {root_path}: {url}")
    return canonical


def validate_canonical_source_url(source_id: str, source_url: str, canonical_url: str) -> str:
    """Validate an ordinary canonical URL or an exact reviewed publisher alias."""
    if source_id == "docs-cloud-f5-com":
        alias = _DOCS_CANONICAL_ALIASES.get(source_url.removesuffix("/"))
        if alias is not None and canonical_url in {alias, alias + "/"}:
            return alias
    return validate_source_url(source_id, canonical_url)


def infer_source(url: str) -> str | None:
    """Infer a source only after its complete URL policy accepts the URL."""
    matches = []
    for source_id in SOURCE_ROOTS:
        try:
            validate_source_url(source_id, url)
        except AllowlistError:
            continue
        matches.append(source_id)
    if len(matches) > 1:
        raise AllowlistError(f"URL matches multiple sources: {url}")
    return matches[0] if matches else None


def validate_asset_url(url: str) -> str:
    canonical = canonicalize_url(url)
    parts = urlsplit(canonical)
    if parts.scheme == "https" and parts.hostname in SCOPED_ASSET_PATHS:
        raw = urlsplit(url.strip())
        has_parameters = bool(raw.query or raw.fragment)
        if (
            raw.netloc.lower() != parts.hostname
            or has_parameters
            or raw.path != parts.path
            or unquote(parts.path) != parts.path
            or not re.fullmatch(SCOPED_ASSET_PATHS[parts.hostname], parts.path)
        ):
            raise AllowlistError("asset URL is outside its reviewed public media route")
        return canonical
    if parts.scheme != "https" or parts.hostname not in ASSET_HOSTS:
        raise AllowlistError(f"asset URL is outside the F5 allowlist: {url}")
    return canonical


def stable_path(source_id: str, url: str) -> PurePosixPath:
    canonical = validate_source_url(source_id, url)
    parts = urlsplit(canonical)
    root = urlsplit(SOURCE_ROOTS[source_id]).path.rstrip("/")
    relative = (
        parts.path.strip("/") if source_id == "www-f5-com" else parts.path[len(root) :].strip("/")
    )
    if source_id == "community-f5-com":
        return PurePosixPath("t", parts.path.rsplit("/", 1)[-1])
    if source_id == "my-f5-com":
        match = re.search(r"K\d{6,}", relative, re.IGNORECASE)
        relative = match.group(0).upper() if match else relative
    safe = [
        re.sub(r"[^A-Za-z0-9._-]+", "-", item).strip(".-") or "index"
        for item in relative.split("/")
        if item
    ]
    return PurePosixPath(*safe) if safe else PurePosixPath("index")
