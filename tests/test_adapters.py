from pathlib import Path

import pytest

from html_to_markdown.adapters.docs_cloud import DocsCloudAdapter
from html_to_markdown.adapters.my_f5 import MyF5Adapter
from html_to_markdown.errors import AuthenticationWallError, NavigationOnlyError, NotFoundError
from html_to_markdown.models import FetchResult
from html_to_markdown.render import render_html

FIXTURES = Path(__file__).parent / "fixtures"


def fetched(name: str, url: str) -> FetchResult:
    return FetchResult(url=url, final_url=url, status_code=200, html=(FIXTURES / name).read_text())


def test_docs_extraction_and_metadata() -> None:
    adapter = DocsCloudAdapter()
    page = fetched("docs_page.html", "https://docs.cloud.f5.com/docs-v2/platform/how-to/configure")
    adapter.classify_page(page)
    result = adapter.extract(page)
    assert result.metadata.title == "Configure a Service"
    assert result.metadata.category == "platform"
    assert result.metadata.subcategory == "how-to"
    assert result.metadata.publication_date == "2025-01-02"
    assert result.metadata.modification_date == "2025-02-03"
    assert "Global F5 header" not in result.html
    assert "Select Service" not in result.html


def test_docs_extract_preserves_headings_wrapped_in_publisher_fragment_links() -> None:
    url = "https://docs.f5.com/docs-v2/example"
    page = FetchResult(
        url=url,
        final_url=url,
        status_code=200,
        html="""<main>
          <a class="group !no-underline" href="#overview">
            <h2 id="overview">Configure <em>Service Policy</em></h2>
          </a>
          <p>Read the <a href="#overview">overview</a>.</p>
          <img src="/first.png" alt="First image">
          <a class="group !no-underline" href="#other">
            <h3 id="details">Other reference</h3>
          </a>
          <a class="group !no-underline" href="#examples">
            <h3 id="examples">Examples</h3><img src="/second.png" alt="Second image">
          </a>
        </main>""",
    )

    extracted = DocsCloudAdapter().extract(page)
    rendered = render_html(extracted.html, url)

    assert rendered.body.startswith("## Configure *Service Policy*\n")
    assert f"[overview]({url}#overview)" in rendered.body
    assert f"[Other reference]({url}#other)" in rendered.body
    assert extracted.candidate_links == ["#overview", "#overview", "#other", "#examples"]
    assert [asset.alt for asset in rendered.assets] == ["First image", "Second image"]
    assert rendered.body.count("Examples") == 1


def test_docs_extract_preserves_authored_card_prose_without_retaining_controls() -> None:
    url = "https://docs.cloud.f5.com/docs-v2/multi-cloud-network-connect"
    page = FetchResult(
        url=url,
        final_url=url,
        status_code=200,
        html="""<main>
          <section id="f5-docs-content">
            <h1>Network Connect</h1>
            <div class="mdx-custom-component">
              <button onclick="showPanel()">
                <div class="MuiCard-root"><div class="MuiCardContent-root">
                  <h2>Need a Deep Dive?</h2>
                  <p>Connect with our team to architect the best solution.</p>
                  <img src="/icon.svg" alt="" aria-hidden="true">
                  <img src="/diagram.svg" alt="Architecture diagram">
                </div></div>
              </button>
              <button>Return to Top</button>
              <button><div class="MuiCard-root"><div class="MuiCardContent-root">
                <h2>Display control</h2>
              </div></div></button>
            </div>
            <button><div class="MuiCard-root"><div class="MuiCardContent-root">
              <h2>Site chrome</h2><p>Open settings.</p>
            </div></div></button>
          </section>
        </main>""",
    )

    extracted = DocsCloudAdapter().extract(page)
    rendered = render_html(extracted.html, url)

    assert "## Need a Deep Dive?" in rendered.body
    assert "Connect with our team to architect the best solution." in rendered.body
    assert "<button" not in extracted.html and "onclick" not in extracted.html
    assert "Return to Top" not in rendered.body
    assert "Display control" not in rendered.body
    assert "Site chrome" not in rendered.body
    assert [asset.alt for asset in rendered.assets] == ["Architecture diagram"]


def test_docs_extract_keeps_a_leading_figure_before_literal_code() -> None:
    url = "https://docs.f5.com/docs-v2/example"
    page = FetchResult(
        url=url,
        final_url=url,
        status_code=200,
        html=(
            "<main><details><summary>Rule example</summary>"
            "<pre><code><figure><img src='/rule.png' alt='Rule diagram'>"
            "<figcaption>Rule caption</figcaption></figure>"
            "let rule = &quot;&lt;value&gt;&quot;;\n  run(rule);</code></pre>"
            "<pre><code>let next = 2;</code></pre>"
            "</details></main>"
        ),
    )

    extracted = DocsCloudAdapter().extract(page)
    rendered = render_html(extracted.html, url)

    (asset,) = rendered.assets
    assert asset.url == "https://docs.f5.com/rule.png"
    assert rendered.body.count(asset.placeholder) == 1
    assert rendered.body.index(asset.placeholder) < rendered.body.index("Rule caption")
    assert rendered.body.index("Rule caption") < rendered.body.index('let rule = "<value>";')
    assert "\n  run(rule);\n" in rendered.body
    assert rendered.body.count("let next = 2;") == 1


def test_docs_navigation_only_and_soft_404() -> None:
    adapter = DocsCloudAdapter()
    nav = fetched("docs_navigation.html", "https://docs.cloud.f5.com/docs-v2/a")
    with pytest.raises(NavigationOnlyError):
        adapter.extract(nav)
    soft = FetchResult(
        url=nav.url,
        final_url=nav.url,
        status_code=200,
        html="<html><head><title>Page not found</title></head><body>Page not found</body></html>",
    )
    with pytest.raises(NotFoundError):
        adapter.classify_page(soft)


def test_docs_auth_missing_container_and_metadata_fallbacks() -> None:
    adapter = DocsCloudAdapter()
    auth = FetchResult(
        url=adapter.root_url,
        final_url=adapter.root_url,
        status_code=200,
        html="<body>Authentication required. Sign in to your account.</body>",
    )
    with pytest.raises(AuthenticationWallError):
        adapter.classify_page(auth)
    empty = FetchResult(
        url=adapter.root_url,
        final_url=adapter.root_url,
        status_code=200,
        html="<html><body>empty</body></html>",
    )
    with pytest.raises(ValueError, match="no docs-cloud"):
        adapter.extract(empty)
    metadata = adapter.normalize_metadata(empty, empty.html)
    assert metadata.title == "Index"
    assert metadata.category == "documentation"
    assert metadata.publication_date is None
    assert adapter.parse_date("Published Noday 99, 2025", r"Published\s+(.+)") is None
    title_fallback = FetchResult(
        url="https://docs.cloud.f5.com/docs-v2/a",
        final_url="https://docs.cloud.f5.com/docs-v2/a",
        status_code=200,
        html=(
            "<html><head><title>Fallback title</title></head>"
            "<body><main><p>Body</p></main></body></html>"
        ),
    )
    assert adapter.normalize_metadata(title_fallback, title_fallback.html).title == "Fallback title"
    text_soft_404 = FetchResult(
        url=adapter.root_url,
        final_url=adapter.root_url,
        status_code=200,
        html=(
            "<html><head><title>Unexpected</title></head>"
            "<body>The page you requested could not be found</body></html>"
        ),
    )
    with pytest.raises(NotFoundError):
        adapter.classify_page(text_soft_404)


def test_docs_api_shell_requires_rendered_browser_content() -> None:
    adapter = DocsCloudAdapter()
    server_shell = (
        "<html><head><title>F5 Distributed Cloud Services API for fleet</title></head>"
        f"<body><main>{'<li>Shared API navigation</li>' * 30}</main></body></html>"
    )
    rendered = (
        "<html><head><title>F5 Distributed Cloud Services API for fleet</title></head>"
        f"<body><main><div class='api-info'><h1>Fleet</h1><p>{'Fleet configuration. ' * 30}"
        "</p></div></main></body></html>"
    )
    assert adapter.needs_browser(server_shell)
    assert not adapter.needs_browser(rendered)


def test_my_f5_extraction_retains_related_and_removes_recommendations() -> None:
    adapter = MyF5Adapter()
    page = fetched("my_f5_page.html", "https://my.f5.com/manage/s/article/K000123456")
    result = adapter.extract(page)
    assert result.metadata.slug == "k000123456"
    assert result.metadata.category == "support-solution"
    assert result.metadata.publication_date == "2025-09-01"
    assert "Related Content" in result.html
    assert "Recommendation chrome" not in result.html


def test_my_f5_metadata_fallbacks_and_no_truncation() -> None:
    adapter = MyF5Adapter()
    page = FetchResult(
        url="https://my.f5.com/manage/s/article/not-a-k-number",
        final_url="https://my.f5.com/manage/s/article/not-a-k-number",
        status_code=200,
        html=(
            "<html><head><title>Plain article</title></head><body><article>"
            "<h2>Related Content</h2><p>Keep it.</p></article></body></html>"
        ),
    )
    result = adapter.extract(page)
    assert result.metadata.slug == "article"
    assert result.metadata.title == "Plain article"
    assert result.metadata.category == "knowledge"
    assert result.metadata.publication_date is None
    assert "Keep it" in result.html
    assert adapter.parse_date("Published Date: Invalid 99, 2020", "Published Date") is None


def test_my_f5_removes_ui_and_promotional_cards_but_keeps_related_content() -> None:
    page = FetchResult(
        url="https://my.f5.com/manage/s/article/K000123456",
        final_url="https://my.f5.com/manage/s/article/K000123456",
        status_code=200,
        html="""<article>
          <h1>K000123456: Configure a service</h1>
          <p>Published Date: Sep 1, 2025</p>
          <section><h2>Resolution</h2><p>Keep these technical steps.</p></section>
          <section class="promo-card"><h2>Discover F5</h2><a href="/products">Learn More</a></section>
          <section><h2>Related Content</h2><a href="/manage/s/article/K000654321">Related article</a></section>
          <p>Was this information helpful?</p>
        </article>""",
    )
    result = MyF5Adapter().extract(page)
    assert "technical steps" in result.html
    assert "Related Content" in result.html
    assert "Related article" in result.html
    assert "Learn More" not in result.html
    assert "Published Date" not in result.html
    assert "Was this information helpful" not in result.html


@pytest.mark.parametrize(
    ("html", "error"),
    [
        ("<body>Log in Forgot your password</body>", AuthenticationWallError),
        ("<body>We can't find the page you requested</body>", NotFoundError),
        ("<body>Sorry to interrupt CSS Error</body>", ValueError),
    ],
)
def test_my_f5_error_classification(html: str, error: type[Exception]) -> None:
    page = FetchResult(
        url="https://my.f5.com/manage/s/article/K000999999",
        final_url="https://my.f5.com/manage/s/article/K000999999",
        status_code=200,
        html=html,
    )
    with pytest.raises(error):
        MyF5Adapter().classify_page(page)


def test_readiness_and_shadow_dom_scripts_are_explicit() -> None:
    assert "markers" in (MyF5Adapter().readiness_script() or "")
    assert "querySelector" in (DocsCloudAdapter().readiness_script() or "")


def test_public_my_f5_login_instructions_are_not_an_authentication_wall() -> None:
    page = FetchResult(
        url="https://my.f5.com/manage/s/article/K000148082",
        final_url="https://my.f5.com/manage/s/article/K000148082",
        status_code=200,
        html="<article><h1>Sign in troubleshooting</h1><h2>Answer</h2><p>Log in to the console and select your namespace.</p></article>",
    )
    MyF5Adapter().classify_page(page)
