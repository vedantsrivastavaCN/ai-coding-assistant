"""mitmproxy add-on: serve a recorded real page with the model's fixes applied.

Loaded by real_before_after.py as `mitmdump --server-replay flows.mitm -s replay_fixes.py`.
FIX_SPEC (env) points to a JSON file saying which files to change; without it the page is served
unchanged (the "before" runs). Every change made is appended to FIX_LOG, so we can tell a fix that
was applied from one that found nothing to change (e.g. an element the page builds with JavaScript).
"""

import io
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

from PIL import Image

SPEC = json.load(open(os.environ["FIX_SPEC"])) if os.environ.get("FIX_SPEC") else {}
LOG = os.environ.get("FIX_LOG")
HERE = Path(__file__).resolve().parent


def recorded_css():
    """{url: css text} for the stylesheets the model named, read from the recording (FLOWS env)."""
    if not SPEC.get("render-blocking") or not os.environ.get("FLOWS"):
        return {}
    from mitmproxy import io as mitm_io
    found = {}
    with open(os.environ["FLOWS"], "rb") as f:
        for flow in mitm_io.FlowReader(f).stream():
            response = getattr(flow, "response", None)
            if response and "css" in response.headers.get("content-type", "") \
                    and matches(flow.request.pretty_url, SPEC["render-blocking"]):
                found[flow.request.pretty_url] = response.text
    return found


def note(kind, url):
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps({"fix": kind, "url": url[:160]}) + "\n")


def matches(url, wanted):
    """wanted holds URL prefixes as the model printed them: absolute, or a path starting with /."""
    p = urlparse(url)
    path = p.path + ("?" + p.query if p.query else "")
    return any(url.startswith(w) or (w.startswith("/") and path.startswith(w)) for w in wanted if w)


def fix_html(html, page_url):
    def absolute(tag, attr):
        m = re.search(rf'\b{attr}\s*=\s*["\']([^"\']+)["\']', tag)
        return urljoin(page_url, m.group(1)) if m else ""

    def script(m):  # render-blocking: give the named scripts `defer`
        tag = m.group(0)
        src = absolute(tag, "src")
        if src and matches(src, SPEC.get("render-blocking", [])) and not re.search(r"\b(defer|async)\b|type=[\"']module", tag):
            note("render-blocking: defer", src)
            return tag[:-1] + " defer>"
        return tag

    def img(m):
        tag = m.group(0)
        src = absolute(tag, "src")
        srcset = re.search(r'\bsrcset\s*=\s*["\']([^"\']+)', tag)
        urls = [src] + ([urljoin(page_url, s.split()[0]) for s in srcset.group(1).split(",") if s.strip()] if srcset else [])
        # The model may name either LCP fix (or both): remove lazy-loading, add the priority hint.
        lcp = SPEC.get("lazy-lcp") or SPEC.get("lcp-priority")
        if lcp and any(urlparse(u).path == urlparse(lcp).path for u in urls if u):
            if SPEC.get("lazy-lcp") and re.search(r'loading\s*=\s*["\']lazy', tag):
                note("lazy-lcp: removed loading=lazy", lcp)
                tag = re.sub(r'\s*loading\s*=\s*["\']lazy["\']', "", tag)
            if SPEC.get("lcp-priority") and "fetchpriority" not in tag:
                note("lcp-priority: fetchpriority=high", lcp)
                tag = tag.replace("<img", '<img fetchpriority="high"', 1)
        for want, (w, h) in SPEC.get("unsized-images", {}).items():
            if src and matches(src, [want]) and not re.search(r"\bwidth\s*=", tag):
                note("unsized-images: width/height", src)
                tag = tag.replace("<img", f'<img width="{w}" height="{h}"', 1)
                break
        return tag

    html = critical_css(html, page_url)
    if SPEC.get("lcp-hidden") and "<head" in html.lower() and SPEC["lcp-hidden"] not in html:
        note("lcp-hidden: preload", SPEC["lcp-hidden"])  # let the browser find the image from the HTML
        html = re.sub(r"(<head\b[^>]*>)", rf'\1<link rel="preload" as="image" href="{SPEC["lcp-hidden"]}" fetchpriority="high">',
                      html, count=1, flags=re.I)
    html = re.sub(r"<script\b[^>]*>", script, html, flags=re.I)
    return re.sub(r"<img\b[^>]*>", img, html, flags=re.I)


def critical_css(html, page_url):
    """render-blocking CSS: inline what the first screen needs, load the rest later (critical_css.mjs)."""
    if not CSS or not re.search(r"<link\b[^>]*stylesheet", html, re.I):
        return html
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as job:
        json.dump({"html": html, "base": page_url, "css": CSS}, job)
    try:
        out = subprocess.run(["node", str(HERE / "critical_css.mjs"), job.name], cwd=HERE,
                             capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(job.name)
    if out.returncode != 0 or "<html" not in out.stdout.lower():
        note("render-blocking: critical css FAILED", page_url)
        return html
    note(f"render-blocking: critical css ({len(CSS)} stylesheets)", page_url)
    return out.stdout


def fix_image(flow):  # heavy-image: resize to (about) the size shown, and serve WebP
    for want, width in SPEC.get("heavy-image", {}).items():
        if not matches(flow.request.pretty_url, [want]):
            continue
        try:
            image = Image.open(io.BytesIO(flow.response.content))
            if getattr(image, "is_animated", False):
                return
            if image.width > width:
                image = image.resize((width, round(image.height * width / image.width)))
            out = io.BytesIO()
            image.convert("RGBA" if image.mode in ("RGBA", "LA", "P") else "RGB").save(out, "WEBP", quality=75)
        except Exception:
            return
        if out.tell() < len(flow.response.content):
            note(f"heavy-image: webp {len(flow.response.content) // 1024}->{out.tell() // 1024} KiB", flow.request.pretty_url)
            flow.response.content = out.getvalue()
            flow.response.headers["content-type"] = "image/webp"
        return


CSS = recorded_css()


class Fixer:
    def _apply(self, flow):
        if not SPEC or not flow.response or flow.metadata.get("fixed"):
            return
        flow.metadata["fixed"] = True
        kind = flow.response.headers.get("content-type", "")
        if "text/html" in kind:
            flow.response.text = fix_html(flow.response.text, flow.request.pretty_url)
        elif kind.startswith("image/") and "svg" not in kind:
            fix_image(flow)

    # Replayed responses are set during the request hook, so handle both hooks (only once per flow).
    def request(self, flow):
        self._apply(flow)

    def response(self, flow):
        self._apply(flow)


addons = [Fixer()]
