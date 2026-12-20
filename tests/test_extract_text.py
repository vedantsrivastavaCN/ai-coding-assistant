from extractor.pipeline import extract
from extractor.text import extract_text
from pathlib import Path

SAMPLE_PAGE = Path(__file__).parent / "fixtures" / "sample_page.html"


def test_extract_text():
    """
    Verify that text extraction returns
    meaningful content from HTML.
    """

    with open(
        SAMPLE_PAGE,
        encoding="utf-8",
    ) as file:
        html = file.read()

    tag = extract(html)

    text = extract_text(tag)

    assert isinstance(text, str)
    assert text.strip() != ""
    assert len(text) > 100