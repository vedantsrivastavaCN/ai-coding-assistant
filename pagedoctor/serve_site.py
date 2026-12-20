"""
Serve pagedoctor/site/ like a normal, well-configured web server.

It gzips text files and sends long cache headers, so Lighthouse only flags
the problems we added on purpose. Paths that start with /slow wait 1.2 s
before answering, to fake a slow back end.

Usage:  .venv/bin/python pagedoctor/serve_site.py --port 8900
"""

import argparse
import gzip
import mimetypes
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SITE = Path(__file__).resolve().parent / "site"
TEXT_TYPES = ("text/", "application/javascript", "image/svg")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("application/javascript", ".js")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/r/"):  # fake an old URL that redirects to the real page
            self.send_response(301)
            self.send_header("Location", path[len("/r"):])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        short_cache = path.startswith("/nocache/")
        if short_cache:
            path = path[len("/nocache"):]
        if path.startswith("/slow/"):
            time.sleep(1.2)
            path = path[len("/slow"):]
        file = (SITE / path.lstrip("/")).resolve()
        if SITE not in file.parents or not file.is_file():
            self.send_error(404)
            return
        body = file.read_bytes()
        kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", kind + ("; charset=utf-8" if kind.startswith("text/") or "javascript" in kind else ""))
        cache = "no-cache" if kind == "text/html" else "public, max-age=600" if short_cache else "public, max-age=31536000, immutable"
        self.send_header("Cache-Control", cache)
        if kind.startswith(TEXT_TYPES) and "gzip" in self.headers.get("Accept-Encoding", ""):
            body = gzip.compress(body, 6)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # quiet


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8900)
    port = parser.parse_args().port
    print(f"Serving {SITE} on http://localhost:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
