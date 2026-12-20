from url_utils import normalize_url


BASE = "https://example.com/docs/"


def test_tracking_params_are_stripped():
    url = normalize_url(BASE, "/page?utm_source=x&id=7&gclid=abc&fbclid=y")
    assert url == "https://example.com/page?id=7"


def test_trailing_slash_is_removed():
    assert normalize_url(BASE, "/guide/") == "https://example.com/guide"


def test_root_path_keeps_its_slash():
    assert normalize_url(BASE, "/") == "https://example.com/"


def test_fragment_is_dropped():
    assert normalize_url(BASE, "/guide#install") == "https://example.com/guide"


def test_query_is_sorted():
    assert normalize_url(BASE, "/search?b=2&a=1") == "https://example.com/search?a=1&b=2"


def test_relative_link_and_host_case():
    assert normalize_url("https://EXAMPLE.com/docs/intro", "setup") == "https://example.com/docs/setup"
