from extractor.pipeline import process_html
from pathlib import Path

SAMPLE_PAGE = Path(__file__).parent / "fixtures" / "sample_page.html"


def test_process_html():
    """
    Verify that the HTML processing pipeline
    extracts meaningful normalized text.
    """

    with open(
        SAMPLE_PAGE,
        encoding="utf-8",
    ) as file:
        html = file.read()

    text = process_html(html)

    assert isinstance(text, str)
    assert text.strip() != ""
    assert len(text) > 100

    # Replace with text you know exists in your sample page
    assert "Albert Einstein" in text