"""Preserve original tab components and collapse only equivalent responsive siblings."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

_SEMANTIC = [
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "li",
    "ul",
    "ol",
    "table",
    "tr",
    "td",
    "th",
    "pre",
    "code",
    "a",
    "img",
    "br",
]
_ATTRIBUTES = ("href", "src", "data-src", "srcset", "alt", "title", "width", "height")


def _signature(node: Tag, *, omit_label: bool = False) -> tuple[str, tuple[tuple[str, ...], ...]]:
    copied = BeautifulSoup(str(node), "html.parser")
    if omit_label:
        heading = copied.find("h3")
        if isinstance(heading, Tag):
            heading.decompose()
    events = tuple(
        (
            item.name,
            item.get_text(" ", strip=True),
            *(str(item.get(name, "")) for name in _ATTRIBUTES),
        )
        for item in copied.find_all(_SEMANTIC)
    )
    # Inline vector/media and accessible image labels carry relationships too.
    embedded = tuple(
        (
            item.name,
            str(item) if item.name in {"svg", "math"} else "",
            str(item.get("role", "")),
            str(item.get("aria-label", "")),
            *(str(item.get(name, "")) for name in _ATTRIBUTES),
        )
        for item in copied.select("svg, math, picture, source, video, audio, [role=img]")
    )
    return copied.get_text(" ", strip=True), events + embedded


def _desktop_parts(node: Tag) -> list[tuple[str, Tag]]:
    result: list[tuple[str, Tag]] = []
    identifiers: set[str] = set()
    for control in node.select('[role="tab"][aria-controls]'):
        identifier = str(control["aria-controls"])
        targets = node.find_all(id=identifier)
        if len(targets) != 1 or identifier in identifiers:
            return []
        target = targets[0]
        if not isinstance(target, Tag) or target.get("role") != "tabpanel":
            return []
        label = control.get_text(" ", strip=True)
        if not label:
            return []
        identifiers.add(identifier)
        result.append((label, target))
    return result


def _mobile_parts(node: Tag) -> list[tuple[str, Tag]]:
    result = []
    for child in node.find_all(recursive=False):
        if not isinstance(child, Tag):
            continue
        heading = child.find("h3", recursive=False)
        if not isinstance(heading, Tag) or not heading.get_text(" ", strip=True):
            return []
        result.append((heading.get_text(" ", strip=True), child))
    return result


def _remove_permanent_hidden(root: BeautifulSoup) -> None:
    controlled = {
        identifier
        for control in root.select("[aria-controls]")
        for identifier in str(control["aria-controls"]).split()
    }
    for node in root.select("[style]"):
        if node.attrs is None or not re.search(
            r"(?:^|;)\s*display\s*:\s*none\s*(?:!important\s*)?(?:;|$)",
            str(node["style"]),
            re.I,
        ):
            continue
        if (
            node.get("role") == "tabpanel"
            or node.get("id") in controlled
            or any(
                child.get("role") == "tabpanel" or child.get("id") in controlled
                for child in node.find_all(True)
            )
        ):
            continue
        node.decompose()


def _collapse_responsive(root: BeautifulSoup) -> None:
    for desktop in root.find_all(class_="hidden"):
        if desktop.attrs is None or "lg:block" not in desktop.get("class", []):
            continue
        parts = _desktop_parts(desktop)
        if not parts or not isinstance(desktop.parent, Tag):
            continue
        mobiles = [
            sibling
            for sibling in desktop.parent.find_all(recursive=False)
            if isinstance(sibling, Tag) and "lg:hidden" in sibling.get("class", [])
        ]
        if len(mobiles) != 1:
            continue
        mobile = mobiles[0]
        other = _mobile_parts(mobile)
        if len(parts) != len(other):
            continue
        if all(
            label == other_label and _signature(panel) == _signature(content, omit_label=True)
            for (label, panel), (other_label, content) in zip(parts, other, strict=True)
        ):
            mobile.decompose()


def _organize_tabs(root: BeautifulSoup) -> None:
    for tablist in root.select('[role="tablist"]'):
        if tablist.attrs is None or not isinstance(tablist.parent, Tag):
            continue
        container = tablist.parent
        parts = _desktop_parts(container)
        while not parts and isinstance(container.parent, Tag):
            container = container.parent
            parts = _desktop_parts(container)
        if not parts:
            continue
        for label, panel in parts:
            heading = panel.find(re.compile(r"^h[1-6]$"))
            if isinstance(heading, Tag) and heading.get_text(" ", strip=True) == label:
                heading.name = "h3"
            else:
                title = root.new_tag("h3")
                title.string = label
                panel.insert(0, title)
                if isinstance(heading, Tag):
                    heading.name = "h4"
        tablist.decompose()


def preserve_components(root: BeautifulSoup) -> None:
    """Keep inactive bodies, exact source strings, substantive links and media placements."""
    _remove_permanent_hidden(root)
    _collapse_responsive(root)
    _organize_tabs(root)
