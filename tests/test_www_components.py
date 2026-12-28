"""Marketing extraction preserves complete responsive component relationships."""

import pytest
from bs4 import BeautifulSoup

from html_to_markdown.adapters.www_components import preserve_components
from html_to_markdown.adapters.www_f5 import WwwF5Adapter
from html_to_markdown.models import FetchResult
from html_to_markdown.render import render_html

URL = "https://www.f5.com/solutions/web-app-and-api-protection"
CONTENT = """<h4>Close the exposure window</h4><p>Configure TLS before collection; retain the 30 second timeout.</p>
<a class="bg-primary inline-flex" href="/solutions/use-cases/virtual-patching">Learn more</a>
<img src="/original.svg" alt="Original connection" width="300" height="130">
<ul><li>Keep the original route</li></ul>"""


def responsive(content=CONTENT, *, mobile=None):
    other = content if mobile is None else mobile
    return f"""<main><h1>WAAP</h1><h2>Protection</h2>
<div><div class="hidden lg:block">
<div role="tablist"><button role="tab" aria-controls="panel">Virtual patching</button></div>
<div role="tabpanel" id="panel" hidden style="display:none">{content}</div></div>
<div class="lg:hidden"><div><h3>Virtual patching</h3>{other}</div></div></div></main>"""


def extract(html):
    page = FetchResult(url=URL, final_url=URL, status_code=200, html=html)
    return WwwF5Adapter().extract(page)


def test_equivalent_components_preserve_inactive_body_links_and_heading_relationship():
    result = extract(responsive())
    body = render_html(result.html, URL).body
    assert body.count("Configure TLS before collection") == 1
    assert "### Virtual patching" in body
    assert "#### Close the exposure window" in body
    assert "[Learn more](https://www.f5.com/solutions/use-cases/virtual-patching)" in body
    assert result.candidate_links == ["/solutions/use-cases/virtual-patching"]
    assert "lg:hidden" not in result.html


@pytest.mark.parametrize(
    "other",
    [
        CONTENT.replace("30 second", "60 second"),
        CONTENT.replace("/virtual-patching", "/api-security"),
        CONTENT.replace("/original.svg", "/different.svg"),
        CONTENT.replace("Original connection", "Different connection"),
        CONTENT.replace('width="300"', 'width="301"'),
        CONTENT.replace("<ul>", "<ol>").replace("</ul>", "</ol>"),
        CONTENT.replace("<h4>", "<h3>").replace("</h4>", "</h3>"),
        CONTENT + '<a href="/unique">Unique resource</a>',
        CONTENT + "<table><tr><td>Unique limit</td></tr></table>",
    ],
)
def test_different_responsive_content_is_retained(other):
    result = extract(responsive(mobile=other))
    assert "lg:hidden" in result.html
    assert result.html.count("Configure TLS before collection") == 2


def test_permanent_diagnostics_are_removed_without_hiding_controlled_content():
    html = responsive(CONTENT + '<span style="display:none">Renderer diagnostic</span>')
    html = html.replace(
        "<h2>Protection</h2>",
        """<h2>Protection</h2>
<div style="display: none"><p>Permanent hidden chrome</p></div>
<div style="display:none"><button aria-controls="answer">Question</button>
<div id="answer" style="display:none"><p>Preserve this inactive answer.</p></div></div>""",
    )
    result = extract(html)
    assert "Renderer diagnostic" not in result.html
    assert "Permanent hidden chrome" not in result.html
    assert "Preserve this inactive answer." in result.html
    assert "Configure TLS before collection" in result.html


def test_repeated_media_placements_and_substantive_cta_style_links_survive():
    html = """<main><h1>Original relationships</h1>
<p>The same diagram is used in two distinct substantive sections; preserve both placements.</p>
<section class="cta-content"><h2>Connect</h2>
<a class="button cta bg-primary inline-flex" href="/guide">Implementation guide</a>
<img src="/same.svg" alt="Connection"></section>
<section class="related-resource"><h2>Monitor</h2><a href="/monitor">Monitoring guide</a>
<img src="/same.svg" alt="Monitoring"></section>
<a class="button" href="/trial">Request a trial</a></main>"""
    result = extract(html)
    assert result.html.count('src="/same.svg"') == 2
    assert result.candidate_links == ["/guide", "/monitor"]
    assert "Request a trial" not in result.html


def test_exact_authored_metadata_and_link_disagreement_survive():
    html = responsive().replace(
        "<main>",
        """<head>
<meta name="description" content="Original clipped metadata. [C"></head><main>""",
    )
    html = html.replace("</main>", '<a href="/case-studies/q2">Puma North America</a></main>')
    result = extract(html)
    assert result.metadata.description == "Original clipped metadata. [C"
    assert 'href="/case-studies/q2">Puma North America' in result.html


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s.replace('aria-controls="panel"', 'aria-controls="missing"'),
        lambda s: s.replace('aria-controls="panel"', 'aria-controls="panel missing"'),
        lambda s: s.replace('id="panel"', 'id="panel-copy"'),
        lambda s: s.replace('role="tabpanel"', 'role="region"'),
        lambda s: s.replace(">Virtual patching</button>", "></button>"),
        lambda s: s.replace("<h3>Virtual patching</h3>", "<p>Virtual patching</p>"),
        lambda s: s.replace("<h3>Virtual patching</h3>", "<h3></h3>"),
        lambda s: s.replace("<h3>Virtual patching</h3>", "<h3>Different label</h3>"),
        lambda s: s.replace('class="hidden lg:block"', 'class="hidden"'),
        lambda s: s.replace('class="lg:hidden"', 'class="mobile-only"'),
        lambda s: s.replace("</main>", '<div class="lg:hidden">Separate component</div></main>'),
    ],
)
def test_unproven_responsive_pair_cannot_drop_a_variant(change):
    soup = BeautifulSoup(change(responsive()), "html.parser")
    preserve_components(soup)
    assert len(soup.select(".lg\\:hidden")) >= 1 or soup.select_one(".mobile-only") is not None


def test_equal_tab_label_reuses_original_heading_and_uncontrolled_panels_are_retained():
    html = responsive(CONTENT.replace("Close the exposure window", "Virtual patching"))
    result = extract(html)
    assert result.html.count(">Virtual patching</h3>") == 1
    soup = BeautifulSoup(
        """<main><div role="tablist"><button>Unbound control</button></div>
<div role="tabpanel">Uncontrolled but authored content</div></main>""",
        "html.parser",
    )
    preserve_components(soup)
    assert "Uncontrolled but authored content" in str(soup)


def test_next_steps_keeps_substantive_demo_and_resource_links():
    html = """<main><h1>Complete source</h1>
    <p>Preserve this complete guidance and its original resource relationships.</p>
    <section><h2>Next steps</h2><a href="/resources/demos">Watch a demo</a>
    <a href="/trials">Request a trial</a></section></main>"""
    result = extract(html)
    assert "Next steps" in result.html
    assert result.candidate_links == ["/resources/demos"]


def test_preserves_described_conversion_cards_but_removes_standalone_controls():
    html = """<main><h1>Complete source</h1>
    <p>Preserve the complete guidance and its original purchase-option relationships.
    Technical prerequisites and their original details remain in the article body.</p>
    <section><h2>Next steps</h2>
      <a href="/marketplace"><div><div>Try it now</div>
        <div>Use the pay-as-you-go plan without an upfront commitment.</div>
        <div><span>Try it now</span></div></div></a>
      <a href="/trial"><div><span>Request a trial</span></div></a>
    </section></main>"""
    url = "https://www.f5.com/products/distributed-cloud-services/api-security"
    result = WwwF5Adapter().extract(FetchResult(url=url, final_url=url, html=html, status_code=200))
    assert "Next steps" in result.html
    assert "pay-as-you-go plan without an upfront commitment" in result.html
    assert result.candidate_links == ["/marketplace"]
    other_url = url.replace("api-security", "web-app-firewall")
    other = WwwF5Adapter().extract(
        FetchResult(url=other_url, final_url=other_url, html=html, status_code=200)
    )
    assert "pay-as-you-go" not in other.html
    assert other.candidate_links == []


def test_nested_tablist_relocates_labels_into_their_own_panels():
    html = responsive().replace('<div role="tablist">', '<div><div role="tablist">')
    html = html.replace("</button></div>", "</button></div></div>")
    result = extract(html)
    soup = BeautifulSoup(result.html, "html.parser")
    panel = soup.find(id="panel")
    assert panel is not None and panel.find("h3", string="Virtual patching") is not None
    assert soup.select_one('[role="tablist"]') is None


def test_original_faq_heading_is_preserved_once():
    html = """<main><h1>FAQ</h1><button aria-controls="answer"><h3>Original question</h3></button>
    <div id="answer"><p>The complete original substantive answer retains TLS setup and the 30 second timeout before collection.</p></div></main>"""
    result = extract(html)
    soup = BeautifulSoup(result.html, "html.parser")
    assert len(soup.find_all("h3", string="Original question")) == 1


@pytest.mark.parametrize(
    "original,changed",
    [
        (
            '<svg viewBox="0 0 100 100"><path d="M0 0 L50 50"/></svg>',
            '<svg viewBox="0 0 100 100"><path d="M0 0 L75 75"/></svg>',
        ),
        (
            '<div role="img" aria-label="Inbound route"></div>',
            '<div role="img" aria-label="Outbound route"></div>',
        ),
        (
            '<picture><source srcset="/original@2x.svg"></picture>',
            '<picture><source srcset="/different@2x.svg"></picture>',
        ),
    ],
)
def test_different_embedded_media_relationships_cannot_be_collapsed(original, changed):
    result = extract(responsive(CONTENT + original, mobile=CONTENT + changed))
    assert "lg:hidden" in result.html
