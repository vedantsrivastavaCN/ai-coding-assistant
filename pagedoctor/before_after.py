"""Before/after test: does following the model's advice actually make the page faster?

For held-out test pages it:
  1. reads the model's saved diagnosis (results/test/<name>.jsonl),
  2. applies one concrete edit for every performance problem the MODEL named, the edit its "Fix:" line
     describes (problems the model missed stay broken),
  3. runs Lighthouse 3 times on the original and 3 times on the fixed page, and compares medians.

Run from the repo root, with serve_site.py running:
    .venv/bin/python pagedoctor/before_after.py --count 20
"""

import argparse
import json
import random
import re
import statistics
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from evaluate import section, tags

HERE = Path(__file__).resolve().parent
SITE, DATA = HERE / "site", HERE / "data"
OUT = DATA / "before_after"
LIGHTHOUSE = HERE / "node_modules" / ".bin" / "lighthouse"
BASE = "http://localhost:8900"
RUNS = 3
METRICS = {"score": None, "FCP": "first-contentful-paint", "LCP": "largest-contentful-paint",
           "TBT": "total-blocking-time", "CLS": "cumulative-layout-shift", "server": "server-response-time"}


def advised(answer):
    """Problems the model says to fix: everything in the Performance section except its Low impact line."""
    text = section(answer, "Performance problems")
    low = re.search(r"^Low impact.*$", text, re.M)
    return tags(text) - (tags(low.group(0)) if low else set())


def fix_page(html, path, causes):
    """Apply the edit a developer following each named fix would make. Returns (html, path, applied)."""
    applied = []

    def edit(cause, new_html):
        nonlocal html
        if new_html != html:
            applied.append(cause)
            html = new_html

    if "heavy-image" in causes:  # "Resize images to the size they are shown at, serve WebP"
        edit("heavy-image", re.sub(r'hero-(\d)-full\.jpg"( width="3600" height="2400")?',
                                   lambda m: f'hero-{m.group(1)}-800.webp"' + (' width="800" height="533"' if m.group(2) else ""),
                                   html))
    if "lazy-lcp" in causes:  # "Remove loading=lazy from the main image"
        edit("lazy-lcp", re.sub(r'(<div class="hero"><img[^>]*?) loading="lazy"', r"\1", html))
    if "lcp-priority" in causes:  # "Add fetchpriority=high to the main image"
        edit("lcp-priority", re.sub(r'<div class="hero"><img(?![^>]*fetchpriority)', '<div class="hero"><img fetchpriority="high"', html))
    if "render-blocking" in causes:  # "load the rest of the CSS later; give scripts defer"
        new = re.sub(r'(<link rel="stylesheet" href="[^"]*theme-all\.css")>', r"""\1 media="print" onload="this.media='all'">""", html)
        edit("render-blocking", re.sub(r'(<script src="[^"]*analytics-sync\.js")></script>', r"\1 defer></script>", new))
    if "unused-css" in causes:  # "Remove unused rules": none of theme-all.css is used by these pages
        edit("unused-css", re.sub(r'<link rel="stylesheet" href="[^"]*theme-all\.css"[^>]*>\n?', "", html))
    if "long-tasks" in causes:  # "Split long work into small chunks and yield between them"
        chunked = ("function chunked(ms){var left=ms;(function step(){busy(Math.min(10,left));left-=10;"
                   "if(left>0)setTimeout(step,0);})();}")
        new = html.replace("function busy(ms){var t=performance.now();while(performance.now()-t<ms){}}",
                           "function busy(ms){var t=performance.now();while(performance.now()-t<ms){}}" + chunked)
        edit("long-tasks", re.sub(r"busy\((\d+)\)\},", r"chunked(\1)},", new))
    if "unused-js" in causes:  # "Remove unused libraries"
        edit("unused-js", re.sub(r'<script src="[^"]*vendor-bundle\.js" defer></script>\n?', "", html))
    if "legacy-js" in causes:  # "Target modern browsers... stop transpiling": the polyfill bundle goes away
        edit("legacy-js", re.sub(r'<script src="[^"]*legacy-bundle\.js" defer></script>\n?', "", html))
    if "unsized-images" in causes:  # "Add width and height attributes to every image"
        def size(m):
            tag = m.group(0)
            if " width=" in tag:
                return tag
            dims = ' width="400" height="300"' if "photo-" in tag else \
                ' width="800" height="533"' if ".webp" in tag else ' width="3600" height="2400"'
            return tag.replace("<img ", "<img" + dims + " ", 1)
        edit("unsized-images", re.sub(r"<img [^>]*>", size, html))
    if "late-content-shift" in causes:  # "Reserve space for banners with a fixed-height placeholder"
        new = re.sub(r"(<main>|<div class=\"main\">)", r'\1<div id="banner-slot" style="min-height:180px"></div>', html, count=1)
        edit("late-content-shift", new.replace("document.querySelector('main').prepend(b)",
                                               "document.getElementById('banner-slot').appendChild(b)"))
    if "large-dom" in causes:  # "Paginate long lists and tables"
        rows = re.findall(r"<tr><td><span>\d+</span>.*?</tr>", html)
        if len(rows) > 50:
            new = html.replace("".join(rows), "".join(rows[:50]))
            edit("large-dom", new.replace("</tbody></table>", '</tbody></table><a href="?page=2">Next page</a>', 1))
    if "cache-policy" in causes:  # "Serve versioned static files with a long max-age"
        edit("cache-policy", html.replace("/nocache/assets/", "/assets/"))
    if "slow-server" in causes and path.startswith(("/slow/", "/r/slow/")):  # "Cache the HTML at the server/CDN"
        applied.append("slow-server")
        path = path.replace("/slow/", "/", 1)
    if "redirects" in causes and path.startswith("/r/"):  # "Link directly to the final URL"
        applied.append("redirects")
        path = path[2:]
    return html, path, applied


def lighthouse(url, out_file):
    """One Lighthouse run; keeps only the numbers we compare."""
    if out_file.exists():
        return json.loads(out_file.read_text())
    raw = out_file.with_suffix(".raw.json")
    subprocess.run([str(LIGHTHOUSE), url, "--output=json", f"--output-path={raw}", "--quiet",
                    "--only-categories=performance", "--max-wait-for-load=45000",
                    "--chrome-flags=--headless=new --no-first-run"], check=True, timeout=180, capture_output=True)
    report = json.loads(raw.read_text())
    raw.unlink()
    audits = report["audits"]
    row = {name: (round(report["categories"]["performance"]["score"] * 100) if key is None
                  else audits[key]["numericValue"]) for name, key in METRICS.items()}
    row["flagged"] = sorted(k for k, a in audits.items()
                            if a.get("score") is not None and a["score"] < 0.9 and a.get("scoreDisplayMode") == "metricSavings")
    out_file.write_text(json.dumps(row))
    return row


def median_of(runs):
    return {name: statistics.median(r[name] for r in runs) for name in METRICS}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--name", default="tuned-1.7b-v4", help="which saved model run to follow")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--tag", default="", help="suffix for this run's 'after' files and results, e.g. _v4")
    args = parser.parse_args()

    pages = {}
    for f in ("pages.jsonl", "pages_v2.jsonl", "pages_v3.jsonl"):
        for line in open(DATA / f, encoding="utf-8"):
            row = json.loads(line)
            pages[row["id"]] = row
    answers = [json.loads(l) for l in open(HERE / "results" / "test" / f"{args.name}.jsonl", encoding="utf-8")]
    answers = [a for a in answers if a["expected"]["perf"]]  # pages with at least one performance problem
    chosen = random.Random(args.seed).sample(answers, args.count)

    OUT.mkdir(parents=True, exist_ok=True)
    (SITE / "fixed").mkdir(exist_ok=True)
    jobs = []
    for a in chosen:
        page = pages[a["id"]]
        named = advised(a["output"])
        html = (SITE / "p" / f"{a['id']}.html").read_text(encoding="utf-8")
        fixed_html, fixed_path, applied = fix_page(html, page["path"], named)
        (SITE / "fixed" / f"{a['id']}{args.tag}.html").write_text(fixed_html, encoding="utf-8")
        fixed_path = fixed_path.replace(f"/p/{a['id']}.html", f"/fixed/{a['id']}{args.tag}.html")
        a.update(named=sorted(named), applied=applied, before_url=BASE + page["path"], after_url=BASE + fixed_path)
        for k in range(RUNS):
            jobs.append((a["before_url"], OUT / f"{a['id']}_before_{k}.json"))
            jobs.append((a["after_url"], OUT / f"{a['id']}_after{args.tag}_{k}.json"))

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda job: lighthouse(*job), jobs))
    print(f"{len(jobs)} Lighthouse runs done")

    results = []
    for a in chosen:
        runs = {side: [json.loads((OUT / f"{a['id']}_{side}_{k}.json").read_text()) for k in range(RUNS)]
                for side in ("before", f"after{args.tag}")}
        runs["after"] = runs.pop(f"after{args.tag}")
        before, after = median_of(runs["before"]), median_of(runs["after"])
        results.append({"id": a["id"], "expected": a["expected"]["perf"], "named": a["named"], "applied": a["applied"],
                        "missed": sorted(set(a["expected"]["perf"]) - set(a["named"])),
                        "before": before, "after": after,
                        "score_runs": {s: [r["score"] for r in runs[s]] for s in runs},
                        "flagged_after": runs["after"][0]["flagged"]})
    (HERE / "results" / f"before_after{args.tag}.json").write_text(json.dumps(results, indent=2))

    fmt = {"score": "{:.0f}", "FCP": "{:,.0f}", "LCP": "{:,.0f}", "TBT": "{:,.0f}", "CLS": "{:.3f}", "server": "{:,.0f}"}
    print("| Page | Model fixed | Missed | Score | FCP ms | LCP ms | TBT ms | CLS |")
    print("|---|---|---|---|---|---|---|---|")
    for r in results:
        cell = lambda m: f"{fmt[m].format(r['before'][m])} → {fmt[m].format(r['after'][m])}"
        print(f"| {r['id']} | {', '.join(r['applied']) or '-'} | {', '.join(r['missed']) or '-'} | "
              + " | ".join(cell(m) for m in ("score", "FCP", "LCP", "TBT", "CLS")) + " |")
    gains = [r["after"]["score"] - r["before"]["score"] for r in results]
    print(f"\nScore: median {statistics.median(r['before']['score'] for r in results):.0f} → "
          f"{statistics.median(r['after']['score'] for r in results):.0f}; improved on "
          f"{sum(g > 2 for g in gains)}/{len(gains)} pages, unchanged (±2) on {sum(abs(g) <= 2 for g in gains)}, "
          f"worse on {sum(g < -2 for g in gains)}")


if __name__ == "__main__":
    main()
