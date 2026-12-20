import requests

HEADERS = {
    "User-Agent": "ai-coding-assistant-dataset-crawler/0.2 (student research project; polite, 1 req/s)",
}


def download(url):
    """
    Download a page and return its HTML, or None if it fails
    or is not an HTML page.
    """
    try:
        response = requests.get(url, headers=HEADERS, timeout=10)

        if response.status_code != 200:
            return None

        if "text/html" not in response.headers.get("Content-Type", ""):
            return None

        # Many sites (MDN included) send no charset, and requests then guesses Latin-1,
        # which garbles UTF-8 text ("—" becomes "â€”"). HTML today is UTF-8 by default.
        if "charset" not in response.headers.get("Content-Type", "").lower():
            response.encoding = "utf-8"

        return response.text

    except requests.RequestException:
        return None
