"""
Make test web pages with known problems.

Every page is a normal-looking page (blog post, shop item, landing page ...)
with a random set of performance and accessibility problems added on
purpose. Because we add the problems ourselves, we know the right answer
for every page: that is what makes the model's diagnosis checkable.

Writes:
    pagedoctor/site/            the pages and shared assets (served by serve_site.py)
    pagedoctor/data/pages.jsonl one line per page: id, path, template, problems

Usage (from the repo root):
    .venv/bin/python pagedoctor/make_pages.py --count 600 --seed 7
"""

import argparse
import math
import json
import random
import re
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
SITE = HERE / "site"
DATA = HERE / "data"
TEXT_SOURCE = HERE.parent / "datasets" / "final" / "mdn_webdev" / "accepted.jsonl"

# Problems we know how to add. Each one is a small, realistic mistake.
PERF_PROBLEMS = [
    "heavy-hero-image",     # 3,600px JPEG shown at ~800px
    "lazy-lcp-image",       # hero image has loading="lazy"
    "render-blocking-css",  # big stylesheet in <head>, mostly unused
    "render-blocking-js",   # synchronous <script src> in <head>
    "long-main-thread-tasks",  # JS keeps the main thread busy after first paint
    "unsized-images",       # <img> without width/height -> layout shift
    "late-banner-shift",    # banner inserted above content after load
    "unused-javascript",    # large library downloaded, barely used
    "huge-dom",             # thousands of elements
    "slow-server",          # HTML takes ~1.2 s to start arriving
]
A11Y_PROBLEMS = [
    "image-alt", "button-name", "label", "color-contrast", "heading-order",
    "html-has-lang", "link-name", "meta-viewport", "tabindex", "listitem",
    "document-title",
]

# Version 2 adds problems that real sites have but v1 pages didn't (found by the real-website test).
PERF_PROBLEMS_V2 = PERF_PROBLEMS + [
    "short-cache",          # images/CSS/JS cached for only 10 minutes
    "redirect",             # the page URL redirects before loading
    "legacy-javascript",    # old polyfills/transpiled code shipped to modern browsers
]
A11Y_PROBLEMS_V2 = A11Y_PROBLEMS + [
    "landmark-one-main", "label-content-name-mismatch", "link-in-text-block", "empty-heading",
    "select-name", "frame-title", "aria-roles", "target-size",
]

VERSION = 1  # set from --version in main()

TEMPLATES = ["blog", "product", "landing", "docs", "restaurant", "portfolio", "news", "event"]
TITLES = {
    "blog": ["Notes on {t}", "What I learned about {t}", "A short guide to {t}"],
    "product": ["{T} Pro - Buy now", "The {T} Kit", "{T} Starter Pack"],
    "landing": ["{T} for teams", "Meet {T}", "{T}: ship faster"],
    "docs": ["{T} reference", "Getting started with {t}", "{T} API overview"],
    "restaurant": ["The {T} Kitchen", "Cafe {T}", "{T} Bistro - Menu"],
    "portfolio": ["{T} Studio", "Work by {T}", "{T} - Designer"],
    "news": ["Today in {t}", "{T} weekly", "Breaking: {t} update"],
    "event": ["{T} Conf 2026", "{T} Meetup", "{T} Summit"],
}
TOPICS = ["flexbox", "web fonts", "forms", "caching", "color", "layout", "animation",
          "images", "tables", "grid", "media queries", "SVG", "canvas", "storage"]


def load_sentences(limit=4000):
    """Real English sentences (from the MDN crawl) so pages read like pages."""
    sentences = []
    with open(TEXT_SOURCE, encoding="utf-8") as file:
        for line in file:
            text = json.loads(line)["text"]
            for s in re.split(r"(?<=[.!?])\s+", text):
                if 60 <= len(s) <= 220 and "{" not in s and "<" not in s:
                    sentences.append(s)
            if len(sentences) >= limit:
                break
    return sentences


def make_assets():
    """Shared files: images in two sizes, a big CSS file, a big JS library."""
    assets = SITE / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    rng = random.Random(1)

    def noisy(width, height, path, quality):
        # Noise compresses badly, so the "heavy" image really is heavy.
        img = Image.effect_noise((width, height), 60).convert("RGB")
        tint = Image.new("RGB", (width, height), (rng.randint(40, 200), 90, 160))
        Image.blend(img, tint, 0.55).save(path, quality=quality)

    def smooth(width, height, path, seed):
        # A soft gradient with a few shapes: what a well-compressed photo weighs.
        r = random.Random(seed)
        img = Image.linear_gradient("L").resize((width, height)).convert("RGB")
        tint = Image.new("RGB", (width, height), (r.randint(60, 200), r.randint(60, 200), 170))
        Image.blend(img, tint, 0.6).save(path, quality=70)

    for n in range(3):
        noisy(3600, 2400, assets / f"hero-{n}-full.jpg", 92)   # ~5 MB, the "heavy" mistake
        smooth(800, 533, assets / f"hero-{n}-800.webp", n)     # right size, modern format
        smooth(400, 300, assets / f"photo-{n}.webp", 10 + n)

    rules = [f".unused-{i} {{ margin: {i % 9}px; padding: {i % 7}px; color: #{i % 999:03d}; "
             f"border: 1px solid #{(i * 7) % 999:03d}; }}" for i in range(4000)]
    (assets / "theme-all.css").write_text("\n".join(rules))  # ~280 KB, almost all unused

    # Random names and strings so gzip can't shrink it to nothing (real bundles don't shrink 20x either).
    word = lambda: "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randint(6, 14)))
    funcs = [f"function {word()}{i}(a,b){{var {word()}=a*{rng.randint(1, 999)};return '{word()} {word()} {word()}'+b;}}"
             for i in range(2500)]
    (assets / "vendor-bundle.js").write_text("\n".join(funcs) + "\nwindow.vendorReady=true;")
    (assets / "analytics-sync.js").write_text(
        "\n".join(f"var trk{i}=function(){{return {i};}};" for i in range(3000)))
    (assets / "base.css").write_text(BASE_CSS)
    (assets / "frame.html").write_text("<!doctype html><html lang=en><title>Map</title><p>Map widget</p></html>")
    # Typical transpiler + polyfill output (Babel helpers, core-js style polyfills).
    (assets / "legacy-bundle.js").write_text(LEGACY_JS + "\n".join(funcs[:300]))


LEGACY_JS = """
function _classCallCheck(a,n){if(!(a instanceof n))throw new TypeError("Cannot call a class as a function")}
function _toConsumableArray(r){return _arrayWithoutHoles(r)||_iterableToArray(r)||_nonIterableSpread()}
function _nonIterableSpread(){throw new TypeError("Invalid attempt to spread non-iterable instance.\\nIn order to be iterable, non-array objects must have a [Symbol.iterator]() method.")}
var regeneratorRuntime=function(t){"use strict";var r=Object.prototype;return t}({});
Array.prototype.includes||Object.defineProperty(Array.prototype,"includes",{value:function(s){return this.indexOf(s)!==-1}});
Array.prototype.flat||(Array.prototype.flat=function(){return this.reduce(function(a,b){return a.concat(b)},[])});
Object.entries||(Object.entries=function(o){return Object.keys(o).map(function(k){return[k,o[k]]})});
String.prototype.trimEnd||(String.prototype.trimEnd=function(){return this.replace(/\\s+$/,"")});
Promise.prototype.finally||(Promise.prototype.finally=function(f){return this.then(f,f)});
"""

BASE_CSS = """
:root{--ink:#1d2433;--muted:#4b5566;--line:#e3e6ec;--accent:#2457d6}
*{box-sizing:border-box}body{margin:0;font:16px/1.6 system-ui,sans-serif;color:var(--ink)}
header,footer{padding:16px 24px;border-bottom:1px solid var(--line)}footer{border-top:1px solid var(--line)}
nav a{margin-right:14px;color:var(--accent)}main{max-width:860px;margin:0 auto;padding:24px}
.hero img{width:100%;height:auto;display:block;border-radius:8px}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.grid img{width:100%;height:auto}.btn{background:var(--accent);color:#fff;border:0;padding:10px 16px;border-radius:6px}
.card{border:1px solid var(--line);border-radius:8px;padding:12px}.banner{background:#fff4d6;padding:16px}
"""


def page_html(page_id, template, perf, a11y, rng, sentences):
    """Build one page's HTML with the chosen problems added."""
    topic = rng.choice(TOPICS)
    title = rng.choice(TITLES[template]).format(t=topic, T=topic.title())
    hero_n = rng.randint(0, 2)
    para = lambda k: " ".join(rng.sample(sentences, k))
    a = "/nocache/assets" if "short-cache" in perf else "/assets"  # short cache lifetime on static files

    head = ['<meta charset="utf-8">']
    head.append('<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">'
                if "meta-viewport" in a11y else
                '<meta name="viewport" content="width=device-width, initial-scale=1">')
    if "document-title" not in a11y:
        head.append(f"<title>{title}</title>")
    head.append(f"<style>{BASE_CSS}</style>")  # small critical CSS is inlined, as it should be
    if "render-blocking-css" in perf:
        head.append(f'<link rel="stylesheet" href="{a}/theme-all.css">')
    if "render-blocking-js" in perf:
        head.append(f'<script src="{a}/analytics-sync.js"></script>')

    # Hero image: the page's Largest Contentful Paint element.
    if "heavy-hero-image" in perf:
        src, size = f"{a}/hero-{hero_n}-full.jpg", ""
    else:
        src, size = f"{a}/hero-{hero_n}-800.webp", ' width="800" height="533"'
    if "unsized-images" in perf:
        size = ""
    elif not size:
        size = ' width="3600" height="2400"'
    lazy = ' loading="lazy"' if "lazy-lcp-image" in perf else ' fetchpriority="high"'
    alt = "" if "image-alt" in a11y else f' alt="{topic.title()} hero photo"'
    hero = f'<div class="hero"><img src="{src}"{size}{lazy}{alt}></div>'

    h_low = "h4" if "heading-order" in a11y else "h2"
    contrast = ' style="color:#aaa"' if "color-contrast" in a11y else ""
    if "label-content-name-mismatch" in a11y and "button-name" not in a11y:
        button = '<button class="btn" aria-label="Submit form">Get started</button>'
    else:
        button = ('<button class="btn"><svg width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6"/></svg></button>'
                  if "button-name" in a11y else '<button class="btn">Get started</button>')
    link = ('<a href="/share"><svg width="16" height="16" aria-hidden="true"><rect width="16" height="16"/></svg></a>'
            if "link-name" in a11y else '<a href="/share">Share this page</a>')
    field = ('<input type="email" name="email">' if "label" in a11y else
             '<label for="em">Email</label> <input id="em" type="email">')
    tab = ' tabindex="3"' if "tabindex" in a11y else ""
    items = ("<div>" + "".join(f"<li>{w}</li>" for w in ("Fast", "Simple", "Free")) + "</div>"
             if "listitem" in a11y else
             "<ul>" + "".join(f"<li>{w}</li>" for w in ("Fast", "Simple", "Free")) + "</ul>")

    inline_link = ('<a href="/guide" style="color:inherit;text-decoration:none">the full guide</a>'
                   if "link-in-text-block" in a11y else '<a href="/guide">the full guide</a>')
    select = ('<select name="size"><option>Small</option><option>Large</option></select>' if "select-name" in a11y
              else '<label for="sz">Size</label> <select id="sz"><option>Small</option><option>Large</option></select>')
    frame = ('<iframe src="/assets/frame.html" width="300" height="80"></iframe>' if "frame-title" in a11y
             else '<iframe src="/assets/frame.html" width="300" height="80" title="Map"></iframe>')
    tile = '<div role="buton" class="card">Free shipping</div>' if "aria-roles" in a11y else '<div class="card">Free shipping</div>'
    icon = 'style="display:inline-block;width:12px;height:12px;margin:0"' if "target-size" in a11y \
        else 'style="display:inline-block;width:32px;height:32px;margin:4px"'
    social = "".join(f'<a href="/s{n}" aria-label="{name}" {icon}>&#9679;</a>' for n, name in enumerate(["X", "GitHub", "Mail"]))
    main_open, main_close = ('<div class="main">', "</div>") if "landmark-one-main" in a11y else ("<main>", "</main>")
    empty = "<h2></h2>" if "empty-heading" in a11y else ""
    v2 = version_two(perf, a11y)

    photo_size = "" if "unsized-images" in perf else ' width="400" height="300"'
    gallery = "".join(f'<img src="{a}/photo-{n}.webp"{photo_size} loading="lazy" alt="Photo {n + 1}">'
                      for n in range(3))

    body = [f"<header><nav><a href=\"/\"{tab}>Home</a><a href=\"/about\">About</a>"
            f"<a href=\"/contact\">Contact</a></nav></header>", main_open,
            f"<h1>{title}</h1>", hero, f"<p{contrast}>{para(3)}</p>",
            f"<{h_low}>Why it matters</{h_low}>", f"<p>{para(3)}</p>", items,
            f'<div class="grid">{gallery}</div>', f"<h2>Details</h2><p>{para(4)}</p>",
            f'<div class="card">{field} {button}</div>', f"<p>{link}</p>"]
    if v2:
        body += [f"<p>Read {inline_link} for details.</p>", empty, f'<div class="card">{select}</div>', frame, tile,
                 f"<p>Follow us: {social}</p>"]
    if "huge-dom" in perf:
        # v1/v2 always used 1,600 rows (~11,000 elements). v3 varies it (~1,500 to ~11,000) so the model
        # learns that a moderately big DOM matters less than, say, a 3-second image problem.
        n_rows = int(math.exp(rng.uniform(math.log(200), math.log(1600)))) if VERSION == 3 else 1600
        rows = "".join(f"<tr><td><span>{i}</span></td><td><span>{topic}</span></td><td><em>row {i}</em></td></tr>"
                       for i in range(n_rows))
        body.append(f"<h2>All entries</h2><table><thead><tr><th>#</th><th>Topic</th><th>Note</th></tr></thead>"
                    f"<tbody>{rows}</tbody></table>")
    body.append(f"<p>{para(2)}</p>{main_close}<footer><p>&copy; 2026 {topic.title()}</p></footer>")

    scripts = []
    if "unused-javascript" in perf:
        scripts.append(f'<script src="{a}/vendor-bundle.js" defer></script>')
    if "legacy-javascript" in perf:
        scripts.append(f'<script src="{a}/legacy-bundle.js" defer></script>')
    if "late-banner-shift" in perf:
        scripts.append("<script>setTimeout(function(){var b=document.createElement('div');b.className='banner';"
                       "b.style.height='180px';b.textContent='Sale! 20% off everything this week.';"
                       "document.querySelector('main').prepend(b);},900);</script>")
    if "long-main-thread-tasks" in perf:
        scripts.append("<script>function busy(ms){var t=performance.now();while(performance.now()-t<ms){}}"
                       "addEventListener('load',function(){setTimeout(function(){busy(260)},40);"
                       "setTimeout(function(){busy(320)},400);setTimeout(function(){busy(240)},800);});</script>")

    lang = "" if "html-has-lang" in a11y else ' lang="en"'
    return (f"<!doctype html>\n<html{lang}>\n<head>\n" + "\n".join(head) + "\n</head>\n<body>\n"
            + "\n".join(body + scripts) + "\n</body>\n</html>\n")


def version_two(perf, a11y):
    """v2 pages get the extra blocks (always, so clean v2 pages show the correct version too)."""
    return VERSION >= 2


def main():
    global VERSION
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=600)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--version", type=int, default=1,
                        help="2 adds the extra problem types; 3 = v2 plus a large DOM of varied size on half the pages")
    args = parser.parse_args()
    VERSION = args.version
    perf_list = PERF_PROBLEMS_V2 if VERSION >= 2 else PERF_PROBLEMS
    a11y_list = A11Y_PROBLEMS_V2 if VERSION >= 2 else A11Y_PROBLEMS
    prefix_id = {1: "syn", 2: "syn2", 3: "syn3"}[VERSION]
    pages_file = DATA / {1: "pages.jsonl", 2: "pages_v2.jsonl", 3: "pages_v3.jsonl"}[VERSION]

    rng = random.Random(args.seed)
    sentences = load_sentences()
    make_assets()
    (SITE / "p").mkdir(parents=True, exist_ok=True)
    DATA.mkdir(exist_ok=True)

    with open(pages_file, "w", encoding="utf-8") as out:
        for i in range(args.count):
            page_id = f"{prefix_id}_{i:04d}"
            # About 1 in 12 pages is clean, so the model also learns to say "this page is fine".
            clean = rng.random() < 0.08
            perf = [] if clean else rng.sample(perf_list, rng.choice([0, 1, 1, 2, 2, 3, 4]))
            if VERSION == 3 and not clean and "huge-dom" not in perf and rng.random() < 0.5:
                perf.append("huge-dom")
            a11y = [] if clean else rng.sample(a11y_list, rng.choice([0, 0, 1, 1, 2, 3]))
            template = rng.choice(TEMPLATES)
            html = page_html(page_id, template, perf, a11y, rng, sentences)
            (SITE / "p" / f"{page_id}.html").write_text(html, encoding="utf-8")
            prefix = ("/r" if "redirect" in perf else "") + ("/slow" if "slow-server" in perf else "")
            out.write(json.dumps({"id": page_id, "path": f"{prefix}/p/{page_id}.html", "template": template,
                                  "perf": sorted(perf), "a11y": sorted(a11y)}) + "\n")
    print(f"Wrote {args.count} pages to {SITE / 'p'} and {pages_file}")


if __name__ == "__main__":
    main()
