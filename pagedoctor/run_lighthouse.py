"""
Run Lighthouse (performance + accessibility, mobile settings) on many pages.

Two kinds of input:
    --pages data/pages.jsonl   our test pages (served by serve_site.py)
    --urls  data/real_urls.txt real public pages, one URL per line

Each report is saved to pagedoctor/data/lhr/<id>.json with the bulky parts
(screenshots, raw network logs) removed. Already-finished pages are skipped,
so the run can be stopped and started again.

Usage (from the repo root, with serve_site.py running for --pages):
    .venv/bin/python pagedoctor/run_lighthouse.py --pages pagedoctor/data/pages.jsonl --workers 2
"""

import argparse
import hashlib
import json
import subprocess
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
LHR_DIR = HERE / "data" / "lhr"
LIGHTHOUSE = HERE / "node_modules" / ".bin" / ("lighthouse.cmd" if os.name == "nt" else "lighthouse")  # Windows needs .cmd
DROP_AUDITS = {"screenshot-thumbnails", "final-screenshot", "full-page-screenshot",
               "script-treemap-data", "main-thread-tasks", "network-requests"}


def slim(report):
    """Keep what the diagnosis needs; drop screenshots and raw logs."""
    for key in ("i18n", "timing", "fullPageScreenshot", "entities", "stackPacks"):
        report.pop(key, None)
    for audit_id in DROP_AUDITS:
        report["audits"].pop(audit_id, None)
    return report


def run_one(job, base_url):
    page_id, url = job["id"], job.get("url") or base_url + job["path"]
    LHR_DIR.mkdir(parents=True, exist_ok=True)  # missing in a fresh clone (generated data isn't in git)
    out = LHR_DIR / f"{page_id}.json"
    if out.exists():
        return page_id, "skipped"
    raw = LHR_DIR / f"{page_id}.raw.json"
    cmd = [str(LIGHTHOUSE), url, "--output=json", f"--output-path={raw}", "--quiet",
           "--only-categories=performance,accessibility", "--max-wait-for-load=45000",
           "--chrome-flags=--headless=new --no-first-run"]
    started = time.time()
    try:
        subprocess.run(cmd, check=True, timeout=180, capture_output=True)
        report = json.loads(raw.read_text(encoding="utf-8"))
        if report.get("runtimeError"):
            return page_id, "error: " + report["runtimeError"].get("code", "?")
        report["pagedoctor"] = {"id": page_id, "url": url, "seconds": round(time.time() - started, 1)}
        out.write_text(json.dumps(slim(report)))
        return page_id, "ok"
    except Exception as err:  # keep going; one bad page must not stop the batch
        return page_id, f"error: {type(err).__name__}"
    finally:
        raw.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", help="pages.jsonl from make_pages.py")
    parser.add_argument("--urls", help="text file with one public URL per line")
    parser.add_argument("--base-url", default="http://localhost:8900")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    if args.pages:
        jobs = [json.loads(line) for line in open(args.pages, encoding="utf-8")]
    else:
        urls = [u.strip() for u in open(args.urls, encoding="utf-8") if u.strip() and not u.startswith("#")]
        jobs = [{"id": "real_" + hashlib.sha1(u.encode()).hexdigest()[:10], "url": u} for u in urls]
    if args.limit:
        jobs = jobs[: args.limit]

    LHR_DIR.mkdir(parents=True, exist_ok=True)
    done = 0
    with ThreadPoolExecutor(args.workers) as pool:
        for page_id, status in pool.map(lambda j: run_one(j, args.base_url), jobs):
            done += 1
            print(f"[{done}/{len(jobs)}] {page_id} {status}", flush=True)


if __name__ == "__main__":
    main()
