from extractor.pipeline import extract
from pathlib import Path

SAMPLE_PAGE = Path(__file__).parent / "fixtures" / "sample_page.html"


def test_extract():
    """
    Verify that the extraction pipeline
    returns the primary content node.
    """

    with open(
        SAMPLE_PAGE,
        encoding="utf-8",
    ) as file:
        html = file.read()

    best = extract(html)

    assert best is not None

    assert best.get_text(strip=True) != ""

    assert len(best.get_text()) > 100