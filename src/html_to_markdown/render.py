"""Deterministic HTML cleanup, Markdown rendering, and frontmatter."""

from __future__ import annotations

import hashlib
import re
from typing import Any, cast
from urllib.parse import urljoin

import yaml
from bs4 import BeautifulSoup, Tag
from markdownify import MarkdownConverter

from .models import AssetReference, PageMetadata, RenderedPage

FRONTMATTER_ORDER = (
    "metadata_schema",
    "sourceId",
    "title",
    "slug",
    "url",
    "category",
    "publication_date",
    "modification_date",
    "content_hash",
    "tags",
    "description",
    "subcategory",
    "breadcrumb",
    "product",
    "content_type",
    "task_type",
    "canonical_url",
    "last_updated",
    "language",
    "aliases",
    "lifecycle",
    "replacement_url",
    "related_documents",
)

CHROME_SELECTORS = (
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "form",
    "button",
    '[role="navigation"]',
    '[role="search"]',
    '[aria-label*="cookie" i]',
    '[class*="cookie" i]',
    '[class*="share" i]',
    '[class*="recommend" i]',
    '[class*="search" i]',
    ".breadcrumbs + aside",
)


class DeterministicConverter(MarkdownConverter):
    """Markdownify with stable fenced code and callout behavior."""

    def escape(self, text: str, parent_tags: set[str]) -> str:
        escaped = cast(Any, super()).escape(text.replace("\\", "\\\\"), parent_tags)
        return str(escaped).replace("<", r"\<").replace(">", r"\>")

    def convert_summary(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        return "\n\n" + text.strip() + "\n\n"

    def convert_a(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if not el.get("href") or "_noformat" in parent_tags:
            return str(cast(Any, super()).convert_a(el, text, parent_tags))
        complex_content = el.find(["pre", "table", "ul", "ol", "blockquote"]) is not None or any(
            "\n" in code.get_text() for code in el.find_all(["code", "kbd", "samp"])
        )
        if complex_content:
            heading = el.find(re.compile(r"^h[1-6]$"))
            label = (
                heading.get_text(" ", strip=True)
                if isinstance(heading, Tag)
                else str(el.get("aria-label") or el.get("title") or el["href"])
            )
            link = cast(Any, super()).convert_a(el, self.escape(label, parent_tags), parent_tags)
            return text.rstrip() + "\n\n" + str(link).strip() + "\n\n"
        if "_inline" not in parent_tags and el.find(
            ["div", "p", "h1", "h2", "h3", "h4", "h5", "h6"]
        ):
            return str(cast(Any, super()).process_tag(el, parent_tags | {"_inline"}))
        return str(cast(Any, super()).convert_a(el, text, parent_tags))

    # Markdownify dispatches headings through this exact public method name.
    # pylint: disable-next=invalid-name
    def convert_hN(self, n: int, el: Tag, text: str, parent_tags: set[str]) -> str:
        if "a" in parent_tags and "_inline" in parent_tags:
            return " " + text.strip() + " "
        images = el.find_all("img")
        if len(images) == 1 and "a" not in parent_tags and not el.find("a"):
            image = images[0]
            caption = image.get("alt")
            if (
                isinstance(caption, str)
                and caption.startswith("Figure: ")
                and el.get_text(" ", strip=True) == caption
            ):
                # The publisher wraps one figure and its duplicated caption in a heading.
                figure = self.convert_img(image, "", parent_tags - {"_inline"})
                return "\n\n" + figure.strip() + "\n\n"
        return str(cast(Any, super()).convert_hN(n, el, text, parent_tags))

    def convert_img(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if "a" in parent_tags:
            parent_tags = parent_tags - {"_inline"}
        elif "td" in parent_tags or "th" in parent_tags:
            cell = el.find_parent(["td", "th"])
            # Image-only cells are used for legends, including icons with no alt text.
            if isinstance(cell, Tag) and not cell.get_text(" ", strip=True):
                parent_tags = parent_tags - {"_inline"}
        return str(cast(Any, super()).convert_img(el, text, parent_tags))

    def convert_details(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        return "\n\n" + text.strip() + "\n\n"

    def convert_pre(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        candidate = el.find("code")
        code = candidate if isinstance(candidate, Tag) else None
        root = code if code else el
        code_lines = root.select(".ec-line .code")
        if code_lines:
            raw = "\n".join(line.get_text() for line in code_lines)
        else:
            for line_break in root.select("br"):
                line_break.replace_with("\n")
            raw = root.get_text()
        language = ""
        classes = code.get("class", []) if code else []
        for value in classes:
            if str(value).startswith(("language-", "lang-")):
                language = str(value).split("-", 1)[1]
                break
        return f"\n```{language}\n{raw.rstrip()}\n```\n"

    def convert_div(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        classes = " ".join(str(item) for item in el.get("class", []))
        if re.search(r"callout|admonition|alert", classes, re.IGNORECASE):
            lines = [f"> {line}" if line else ">" for line in text.strip().splitlines()]
            return "\n" + "\n".join(lines) + "\n"
        return str(cast(Any, super()).convert_div(el, text, parent_tags))


def normalize_body(body: str) -> str:
    value = body.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in value.splitlines()]
    value = "\n".join(lines)
    value = re.sub(r"\n{3,}", "\n\n", value).strip()
    return f"{value}\n"


def content_hash(body: str) -> str:
    return hashlib.sha256(normalize_body(body).encode()).hexdigest()


def render_html(html: str, base_url: str) -> RenderedPage:
    soup = BeautifulSoup(html, "html.parser")
    for selector in CHROME_SELECTORS:
        for element in soup.select(selector):
            element.decompose()
    assets: list[AssetReference] = []
    for index, image in enumerate(soup.find_all("img")):
        if not isinstance(image, Tag):
            continue
        raw_source = image.get("src") or image.get("data-src")
        source = str(raw_source) if raw_source else ""
        if not source or source.startswith("data:") or image.get("role") == "presentation":
            image.decompose()
            continue
        absolute = urljoin(base_url, source)
        placeholder = f"asset://{index:08d}"
        image["src"] = placeholder
        raw_alt = image.get("alt", "")
        assets.append(AssetReference(url=absolute, placeholder=placeholder, alt=str(raw_alt)))
    for anchor in soup.find_all("a"):
        href = anchor.get("href")
        if href:
            anchor["href"] = urljoin(base_url, href)
    markdown = DeterministicConverter(
        heading_style="ATX", bullets="-", strong_em_symbol="*", strip=["span"]
    ).convert_soup(soup)
    return RenderedPage(body=normalize_body(markdown), assets=assets)


def serialize_document(metadata: PageMetadata, body: str) -> str:
    normalized = normalize_body(body)
    metadata.content_hash = content_hash(normalized)
    raw = metadata.model_dump(by_alias=True, mode="json")
    ordered = {
        key: raw[key]
        for key in FRONTMATTER_ORDER
        if raw.get(key) is not None
        or key
        in {
            "publication_date",
            "modification_date",
            "tags",
            "product",
            "last_updated",
            "aliases",
            "replacement_url",
            "related_documents",
        }
    }
    frontmatter = yaml.safe_dump(
        ordered, allow_unicode=True, default_flow_style=False, sort_keys=False, width=1000
    ).strip()
    return f"---\n{frontmatter}\n---\n\n{normalized}"


def split_document(document: str) -> tuple[dict[str, object], str]:
    match = re.match(r"^---\n(.*?)\n---\n\n?(.*)$", document, re.DOTALL)
    if not match:
        raise ValueError("document has no YAML frontmatter")
    data = yaml.safe_load(match.group(1))
    if not isinstance(data, dict):
        raise ValueError("frontmatter must be a mapping")
    return data, normalize_body(match.group(2))
