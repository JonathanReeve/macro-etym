"""Unit tests for Streamlit pages (Analyzer, Examples, About) and SEO/citation files."""

from pathlib import Path
import xml.etree.ElementTree as ET

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent


def test_analyzer_page_renders():
    at = AppTest.from_file(str(ROOT / "macroetym" / "web_ui.py"), default_timeout=20).run()
    assert not at.exception, f"Analyzer page raised: {at.exception}"
    titles = [t.value for t in at.title]
    assert any("Macro-Etymological Analyzer" in t for t in titles)
    markdown_blob = "\n".join(m.value for m in at.markdown)
    assert "Demonstration interface" in markdown_blob
    assert "github.com/JonathanReeve/macro-etym" in markdown_blob


def test_about_page_renders():
    at = AppTest.from_string(
        "from macroetym.web_about import render_about_page\nrender_about_page()\n",
        default_timeout=20,
    ).run()
    assert not at.exception, f"About page raised: {at.exception}"
    titles = [t.value for t in at.title]
    assert any("About" in t for t in titles)
    markdown_blob = "\n".join(m.value for m in at.markdown)
    assert "Gerard de Melo" in markdown_blob
    assert "David L. Hoover" in markdown_blob
    assert "Reading Modernism with Machines" in markdown_blob
    assert "10.1057/978-1-137-59569-0_9" in markdown_blob


def test_examples_page_renders():
    import ast
    from macroetym.web_examples import SINGLE_AUTHOR_SCRIPT

    ast.parse(SINGLE_AUTHOR_SCRIPT)

    at = AppTest.from_string(
        "from macroetym.web_examples import render_examples_page\nrender_examples_page()\n",
        default_timeout=20,
    ).run()
    assert not at.exception, f"Examples page raised: {at.exception}"
    titles = [t.value for t in at.title]
    assert any("Examples" in t for t in titles)
    markdown_blob = "\n".join(m.value for m in at.markdown)
    code_blob = "\n".join(c.value for c in at.code)
    assert "Henry James" in markdown_blob
    assert "macroetym corpus-batch" in code_blob
    assert "latinate_content_pct" in code_blob


def test_citation_robots_and_sitemap():
    cff_text = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    assert "cff-version: 1.2.0" in cff_text
    assert "https://macro-etym.org" in cff_text
    assert "10.1057/978-1-137-59569-0_9" in cff_text

    robots_text = (ROOT / "robots.txt").read_text(encoding="utf-8")
    assert "User-agent: *" in robots_text
    assert "Disallow: /_stcore/" in robots_text
    assert "Sitemap: https://macro-etym.org/sitemap.xml" in robots_text

    tree = ET.parse(ROOT / "sitemap.xml")
    urls = [el.text for el in tree.getroot().iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert "https://macro-etym.org/" in urls
    assert "https://macro-etym.org/examples" in urls
    assert "https://macro-etym.org/about" in urls
