"""Before/after test on REAL websites: does following the model's advice make them faster?

We can't edit someone else's site, so for each site we
  1. record it once: Lighthouse loads it through mitmproxy, which saves every response (all domains),
  2. replay the recording 3 times unchanged ("before"),
  3. let the model diagnose the first "before" report,
  4. replay 3 more times with the model's fixes applied by the proxy as it serves the files ("after").
Only fixes that can be made by changing what the server sends are applied: images, render-blocking
files, lazy-loaded LCP image, image sizes. Everything else is listed as "needs a developer".
Replay answers instantly, so server-side problems (slow server, redirects) can't be tested here.

Run from the repo root (needs .venv-mitm with mitmproxy + pillow):
    .venv-mlx/bin/python pagedoctor/real_before_after.py --sites real_072314d454 real_12b8823c60
"""

import argparse
import base64
import json
import os
import re
import signal
import statistics
import subprocess
import time
from pathlib import Path

from build_dataset import SYSTEM, evidence
from evaluate import section, tags
from run_lighthouse import LIGHTHOUSE, slim

HERE = Path(__file__).resolve().parent
OUT = HERE / "data" / "real_before_after"
MITM = HERE.parent / ".venv-mitm" / "bin" / "mitmdump"
FIXABLE = {"heavy-image", "render-blocking", "lazy-lcp", "lcp-priority", "lcp-hidden", "unsized-images"}
METRICS = {"score": None, "FCP": "first-contentful-paint", "LCP": "largest-contentful-paint",
           "TBT": "total-blocking-time", "CLS": "cumulative-layout-shift", "SI": "speed-index"}


def proxy(port, *args, env=None):
    p = subprocess.Popen([str(MITM), "-q", "-p", str(port), "--set", "ssl_insecure=true", *args],
                         env={**os.environ, **(env or {})}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.5)
    return p


def stop(p):
    p.send_signal(signal.SIGINT)
    p.wait(timeout=30)


def lighthouse(url, port, out_file):
    raw = out_file.with_suffix(".raw.json")
    subprocess.run([str(LIGHTHOUSE), url, "--output=json", f"--output-path={raw}", "--quiet",
                    "--only-categories=performance,accessibility", "--max-wait-for-load=45000",
                    f"--chrome-flags=--headless=new --no-first-run --proxy-server=http://127.0.0.1:{port} "
                    "--ignore-certificate-errors"], timeout=240, capture_output=True)
    report = json.loads(raw.read_text())
    raw.unlink()
    if report.get("runtimeError") or report["categories"]["performance"]["score"] is None:
        raise RuntimeError(f"Lighthouse could not score {url}: {(report.get('runtimeError') or {}).get('code', 'no score')}")
    shot = (report["audits"].get("final-screenshot", {}).get("details") or {}).get("data", "")
    if shot.startswith("data:image/jpeg;base64,"):
        out_file.with_suffix(".jpg").write_bytes(base64.b64decode(shot.split(",", 1)[1]))
    report["pagedoctor"] = {"id": out_file.stem, "url": report.get("finalDisplayedUrl") or url}
    out_file.write_text(json.dumps(slim(report)))
    return report


def numbers(report):
    a = report["audits"]
    return {k: (round((report["categories"]["performance"]["score"] or 0) * 100) if key is None
                else a[key]["numericValue"]) for k, key in METRICS.items()}


def model_items(answer):
    """{cause: [file prefixes the model listed under it]} from the Performance section."""
    items, current = {}, None
    for line in section(answer, "Performance problems").splitlines():
        head = re.match(r"\d+\. \*\*.*\*\* \[([a-z0-9-]+)\]", line)
        if head:
            current = head.group(1)
            items[current] = []
        elif current and line.strip().startswith("- "):
            file = line.strip()[2:].split(" — ")[0].split("…")[0].strip()
            if file.startswith(("http", "/")):
                items[current].append(file)
    text = section(answer, "Performance problems")
    also = re.search(r"^Also flagged.*$", text, re.M)  # advised, just not explained in detail
    for tag in tags(also.group(0)) if also else []:
        items.setdefault(tag, [])
    return items  # the "Low impact" line is not advice to fix, so it is left out


def node_items(report, audit_id):
    details = report["audits"].get(audit_id, {}).get("details") or {}
    return [i for i in details.get("items", []) if isinstance(i, dict)] if isinstance(details.get("items"), list) else []


def fix_spec(items, report):
    """Turn the model's named problems + files into concrete edits for the proxy."""
    spec = {}
    if "render-blocking" in items:
        spec["render-blocking"] = items["render-blocking"]
    if "heavy-image" in items:
        spec["heavy-image"] = {}
        for want in items["heavy-image"]:
            rect = next((i.get("node", {}).get("boundingRect") for i in node_items(report, "image-delivery-insight")
                         if str(i.get("url", "")).startswith(want) or want in str(i.get("url", ""))), None)
            spec["heavy-image"][want] = max(64, round(rect["width"] * 2)) if rect and rect.get("width") else 1200
    lcp_causes = [c for c in ("lazy-lcp", "lcp-priority", "lcp-hidden") if c in items]
    if lcp_causes:
        blob = json.dumps(report["audits"].get("lcp-discovery-insight", {}).get("details", {}))
        src = re.search(r'src=\\"([^"\\]+)', blob)
        if src:
            for c in lcp_causes:
                spec[c] = src.group(1).split("…")[0]
    if "unsized-images" in items:
        spec["unsized-images"] = {}
        for i in node_items(report, "unsized-images"):
            rect = (i.get("node") or {}).get("boundingRect") or {}
            url = str(i.get("url", ""))
            if url and rect.get("width") and any(url.startswith(w) or w in url for w in items["unsized-images"] or [url]):
                spec["unsized-images"][url] = [round(rect["width"]), round(rect["height"])]
    return spec


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sites", nargs="+", required=True, help="ids from data/sft/test_real (real_...)")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--port", type=int, default=8899)
    parser.add_argument("--adapter", default=str(HERE / "adapters" / "qwen3-1.7b-v3"))
    parser.add_argument("--tag", default="", help="suffix for this model's diagnosis, fixes and 'after' runs, e.g. _v4")
    args = parser.parse_args()

    from mlx_lm import generate, load
    from mlx_lm.sample_utils import make_sampler
    model, tokenizer = load("mlx-community/Qwen3-1.7B-4bit", adapter_path=args.adapter)

    results = []
    for site in args.sites:
      try:
        url = json.loads((HERE / "data" / "lhr" / f"{site}.json").read_text())["pagedoctor"]["url"]
        d = OUT / site
        d.mkdir(parents=True, exist_ok=True)
        flows = d / "flows.mitm"
        print(f"== {site} {url}", flush=True)
        if not flows.exists():  # 1. record
            p = proxy(args.port, "-w", str(flows))
            lighthouse(url, args.port, d / "recording.json")
            stop(p)

        before_files = [d / f"before_{k}.json" for k in range(args.runs)]  # 2. replay unchanged
        if all(f.exists() for f in before_files):  # the fixes don't change "before": reuse earlier runs
            before = [json.loads(f.read_text()) for f in before_files]
        else:
            p = proxy(args.port, "--server-replay", str(flows), "--set", "server_replay_reuse=true",
                      "--set", "server_replay_extra=404")
            try:
                before = [lighthouse(url, args.port, f) for f in before_files]
            finally:
                stop(p)

        sheet, _ = evidence(json.loads((d / "before_0.json").read_text()))  # 3. diagnose
        prompt = tokenizer.apply_chat_template([{"role": "system", "content": SYSTEM}, {"role": "user", "content": sheet}],
                                               add_generation_prompt=True, enable_thinking=False, tokenize=False)
        answer = re.sub(r"<think>.*?</think>", "", generate(model, tokenizer, prompt, max_tokens=1400,
                                                             sampler=make_sampler(temp=0.0)), flags=re.S).strip()
        (d / f"diagnosis{args.tag}.md").write_text(answer)
        items = model_items(answer)
        spec = fix_spec(items, before[0])
        (d / f"fix_spec{args.tag}.json").write_text(json.dumps(spec, indent=2))

        log = d / f"fix_log{args.tag}.jsonl"  # 4. replay with fixes
        log.unlink(missing_ok=True)
        p = proxy(args.port, "--server-replay", str(flows), "--set", "server_replay_reuse=true",
                  "--set", "server_replay_extra=404", "-s", str(HERE / "replay_fixes.py"),
                  env={"FIX_SPEC": str(d / f"fix_spec{args.tag}.json"), "FIX_LOG": str(log), "FLOWS": str(flows)})
        try:
            after = [lighthouse(url, args.port, d / f"after{args.tag}_{k}.json") for k in range(args.runs)]
        finally:
            stop(p)

        applied = sorted({json.loads(l)["fix"].split(":")[0] for l in open(log)}) if log.exists() else []
        med = lambda reports: {m: statistics.median(numbers(r)[m] for r in reports) for m in METRICS}
        row = {"id": site, "url": url, "named": sorted(items), "fixable_named": sorted(set(items) & FIXABLE),
               "applied": applied, "needs_developer": sorted(set(items) - FIXABLE),
               "before": med(before), "after": med(after),
               "score_runs": {"before": [numbers(r)["score"] for r in before], "after": [numbers(r)["score"] for r in after]}}
        results.append(row)
        print(json.dumps({k: row[k] for k in ("applied", "before", "after")}), flush=True)
      except Exception as err:  # one site failing must not stop the others
        print(f"   skipped: {err}", flush=True)
        results.append({"id": site, "url": url, "error": str(err)[:200]})
      (HERE / "results" / f"real_before_after{args.tag}.json").write_text(json.dumps(results, indent=2))

    print("\n| Site | Fixes applied | Score | FCP ms | LCP ms | TBT ms | CLS |")
    print("|---|---|---|---|---|---|---|")
    for r in results:
        if "error" in r:
            print(f"| {r['url']} | not tested: {r['error'][:60]} | | | | | |")
            continue
        b, a = r["before"], r["after"]
        print(f"| {r['url']} | {', '.join(r['applied']) or 'none could be applied'} | {b['score']:.0f} → {a['score']:.0f} | "
              f"{b['FCP']:,.0f} → {a['FCP']:,.0f} | {b['LCP']:,.0f} → {a['LCP']:,.0f} | {b['TBT']:,.0f} → {a['TBT']:,.0f} | "
              f"{b['CLS']:.3f} → {a['CLS']:.3f} |")


if __name__ == "__main__":
    main()
