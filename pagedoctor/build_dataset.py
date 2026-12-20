"""
Turn Lighthouse reports into training examples for the page doctor.

For every report we write:
    input  = a short "evidence sheet": scores, Core Web Vitals, the LCP
             element, page size, and every check Lighthouse flagged
             (with the offending file or HTML snippet and its learn-more link)
    output = a diagnosis: verdict, problems ranked by impact with the
             numbers that prove them, a concrete fix, and the link to read

The diagnosis is written by rules from the evidence only, so it never states
a number or a link that isn't in the input. Each problem carries a tag such
as [render-blocking] so the evaluation can check answers automatically.

Synthetic pages are split 80/10/10 into train/valid/test; real websites are
kept out of training and go only into a separate test set.

Usage (from the repo root):
    .venv/bin/python pagedoctor/build_dataset.py
"""

import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
LHR_DIR = HERE / "data" / "lhr"
OUT_DIR = HERE / "data" / "sft"  # v1 answers (no 5-item limit) are kept in data/sft_v1

SYSTEM = ("You are Page Doctor, a web performance and accessibility expert. You read a Lighthouse "
          "evidence sheet and explain, in plain English, what makes the page slow or hard to use, "
          "biggest impact first, with a concrete fix for each problem. Only use numbers, files and "
          "links that appear in the evidence. Tag each problem with its [id].")

# Lighthouse checks we report on, grouped into the causes a developer would name.
PERF_AUDITS = ["render-blocking-insight", "image-delivery-insight", "lcp-discovery-insight",
               "document-latency-insight", "unused-javascript", "unused-css-rules", "unsized-images",
               "cls-culprits-insight", "layout-shifts", "long-tasks", "bootup-time", "third-parties-insight",
               "legacy-javascript-insight", "duplicated-javascript-insight", "font-display-insight",
               "cache-insight", "forced-reflow-insight", "redirects", "unminified-javascript", "unminified-css",
               "non-composited-animations", "viewport-insight", "modern-http-insight"]
EVIDENCE_ONLY = {"cls-culprits-insight", "layout-shifts"}  # shown as proof, not a cause on their own
SKIP = {"network-dependency-tree-insight", "interactive", "max-potential-fid", "mainthread-work-breakdown",
        "total-byte-weight", "server-response-time", "bf-cache", "inp-breakdown-insight", "lcp-breakdown-insight",
        "dom-size-insight", "first-contentful-paint", "largest-contentful-paint", "total-blocking-time",
        "cumulative-layout-shift", "speed-index"}

# What each cause means and how to fix it. Plain words, modern fixes.
CAUSES = {
    "slow-server": ("The server is slow to send the HTML",
                    "Nothing can start until the HTML arrives, so every other metric waits for it.",
                    "Cache the HTML at the server or a CDN, and find the slow back-end work (database queries, API calls) behind this page."),
    "render-blocking": ("Render-blocking CSS or JavaScript in the <head>",
                        "The browser won't paint anything until these files are downloaded and run.",
                        "Inline the small CSS needed for the first screen and load the rest later; give scripts `defer` (or `type=\"module\"`) so they don't block painting."),
    "heavy-image": ("Images are much bigger than they need to be",
                    "Large image files take a long time on mobile networks and delay the main content.",
                    "Resize images to the size they are shown at, serve WebP or AVIF, and use `srcset`/`sizes` so phones get small files."),
    "lazy-lcp": ("The main (LCP) image is lazy-loaded",
                 "`loading=\"lazy\"` tells the browser to wait, so the most important image starts late.",
                 "Remove `loading=\"lazy\"` from the main image; keep lazy-loading for images further down."),
    "lcp-priority": ("The main (LCP) image has no high priority hint",
                     "Without a hint the browser downloads it at normal priority, behind less important files.",
                     "Add `fetchpriority=\"high\"` to the main image (only that one)."),
    "lcp-hidden": ("The main (LCP) image is not in the HTML",
                   "The browser can't start downloading it until JavaScript or CSS reveals it.",
                   "Put the image in the HTML as an `<img src>`, or add `<link rel=\"preload\" as=\"image\">` for it in the `<head>`."),
    "long-tasks": ("Long JavaScript tasks block the main thread",
                   "While a long task runs the page can't respond, so taps and scrolls feel frozen.",
                   "Split long work into small chunks and yield between them (`await scheduler.yield()`), move heavy work to a Web Worker, and drop scripts the page doesn't need."),
    "unused-js": ("Lots of JavaScript is downloaded but never used",
                  "Every unused byte still has to be downloaded, parsed and compiled.",
                  "Remove unused libraries, split code per route with dynamic `import()`, and load optional features only when needed."),
    "unused-css": ("Most of the CSS is unused",
                   "Unused rules make the stylesheet bigger and slow down the first paint.",
                   "Remove unused rules (e.g. with a coverage tool or PurgeCSS) and split CSS per page."),
    "unsized-images": ("Images have no width and height",
                       "Without a size the browser can't reserve space, so content jumps when the image loads.",
                       "Add `width` and `height` attributes (or CSS `aspect-ratio`) to every image. If CLS is still high after that, look for content inserted above (banners, ads)."),
    "late-content-shift": ("Content is inserted above what the user is reading",
                           "Something added after load pushes the page down, which causes layout shift.",
                           "Reserve space for banners and ads with a fixed-height placeholder, or show them in an overlay that doesn't move content."),
    "large-dom": ("The page has a very large DOM",
                  "Thousands of elements make every style and layout update slower, which hurts responsiveness.",
                  "Paginate or virtualise long lists and tables, and use `content-visibility: auto` for off-screen sections."),
    "third-party": ("Third-party scripts cost a lot of time",
                    "Scripts from other companies compete with your own code for the network and the main thread.",
                    "Remove third parties you don't need, load the rest with `defer` or after user interaction, and use facades for heavy embeds."),
    "legacy-js": ("Old JavaScript polyfills are shipped to modern browsers",
                  "Polyfills for features every modern browser has add bytes for nothing.",
                  "Target modern browsers in your build (browserslist) and stop transpiling features they already support."),
    "duplicated-js": ("The same JavaScript module is shipped more than once",
                      "Duplicate copies add download and parse time.",
                      "De-duplicate dependencies in your bundler so each library is included once."),
    "font-display": ("Web fonts hide text while they load",
                     "Text stays invisible until the font file arrives.",
                     "Use `font-display: swap` (or `optional`) in `@font-face` and preload the main font."),
    "cache-policy": ("Static files have a short cache lifetime",
                     "Returning visitors have to download the same files again.",
                     "Serve versioned static files with a long `Cache-Control: max-age` (e.g. one year)."),
    "forced-reflow": ("JavaScript forces extra layout work",
                      "Reading layout (like offsetWidth) right after changing styles makes the browser recalculate layout synchronously.",
                      "Batch DOM reads before writes, and avoid reading layout inside loops."),
    "redirects": ("The page goes through redirects",
                  "Each redirect is another round trip before the page can start loading.",
                  "Link directly to the final URL and remove redirect chains."),
    "unminified": ("CSS or JavaScript is not minified",
                   "Unminified files are bigger than they need to be.",
                   "Turn on minification in your build tool."),
    "animations": ("Animations are not composited",
                   "Animating properties like `top` or `width` makes the browser redo layout every frame.",
                   "Animate only `transform` and `opacity`."),
    "viewport": ("The page is not set up for mobile",
                 "Without a proper viewport tag, taps can be delayed and the layout is zoomed out.",
                 "Add `<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">`."),
    "modern-http": ("Files are served over old HTTP",
                    "HTTP/1.1 loads files less efficiently than HTTP/2 or HTTP/3.",
                    "Serve the site over HTTP/2 or HTTP/3 (most CDNs do this by default)."),
}
AUDIT_TO_CAUSE = {
    "render-blocking-insight": "render-blocking", "image-delivery-insight": "heavy-image",
    "lcp-discovery-insight": "lazy-lcp", "document-latency-insight": "slow-server",
    "unused-javascript": "unused-js", "unused-css-rules": "unused-css", "unsized-images": "unsized-images",
    "long-tasks": "long-tasks", "bootup-time": "long-tasks", "third-parties-insight": "third-party",
    "legacy-javascript-insight": "legacy-js", "duplicated-javascript-insight": "duplicated-js",
    "font-display-insight": "font-display", "cache-insight": "cache-policy",
    "forced-reflow-insight": "forced-reflow", "redirects": "redirects", "unminified-javascript": "unminified",
    "unminified-css": "unminified", "non-composited-animations": "animations", "viewport-insight": "viewport",
    "modern-http-insight": "modern-http",
}

# Accessibility rules: plain name and a fix, keyed by axe rule id.
A11Y = {
    "image-alt": ("Images have no alt text", "Add a short `alt` that says what the image shows (use `alt=\"\"` only for decoration)."),
    "button-name": ("Buttons have no accessible name", "Give icon-only buttons a name, e.g. `aria-label=\"Search\"`, or visible text."),
    "link-name": ("Links have no accessible name", "Give icon-only links a name, e.g. `aria-label=\"Share this page\"`, or visible text."),
    "label": ("Form fields have no label", "Connect a `<label for=\"id\">` to each field (a placeholder is not a label)."),
    "color-contrast": ("Text contrast is too low", "Darken the text or lighten the background to reach at least 4.5:1 (3:1 for large text)."),
    "heading-order": ("Heading levels are skipped", "Don't skip levels: after an `<h1>` use `<h2>`, then `<h3>`."),
    "html-has-lang": ("The page has no language set", "Add the language to the root element: `<html lang=\"en\">`."),
    "meta-viewport": ("Zooming is disabled", "Remove `user-scalable=no` and `maximum-scale=1` from the viewport tag so people can zoom."),
    "tabindex": ("Positive tabindex changes the keyboard order", "Use `tabindex=\"0\"` (or none) and order elements in the HTML instead."),
    "listitem": ("List items are outside a list", "Put `<li>` elements inside a `<ul>` or `<ol>`."),
    "document-title": ("The page has no title", "Add a `<title>` that describes the page."),
    "landmark-one-main": ("The page has no main landmark", "Wrap the main content in `<main>` so screen-reader users can jump straight to it."),
    "label-content-name-mismatch": ("Visible text and accessible name don't match", "Make the `aria-label` include the visible text (or remove it), so voice-control users can say what they see."),
    "select-name": ("Dropdowns have no label", "Connect a `<label for=\"id\">` to each `<select>`."),
    "frame-title": ("Frames have no title", "Give each `<iframe>` a `title` that says what it contains."),
    "aria-roles": ("An ARIA role is invalid", "Use a valid role (e.g. `role=\"button\"`), or better, the real element such as `<button>`."),
    "link-in-text-block": ("Links inside text look like plain text", "Underline links inside text, or give them 3:1 contrast with the text around them."),
    "target-size": ("Tap targets are too small or too close", "Make touch targets at least 24×24 px with space between them."),
    "empty-heading": ("A heading is empty", "Put text in every heading or remove the empty one."),
}
DETAIL_LIMIT = 5  # explain the 5 most important problems; list the rest on one line


def clean(text, limit=110):
    text = re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def short_url(url, page_url):
    """Same-site files are shown as a path; others keep their host."""
    if not url:
        return ""
    host = re.match(r"https?://[^/]+", page_url)
    if host and url.startswith(host.group(0)):
        url = url[len(host.group(0)):] or "/"
    return clean(url, 90)


def learn_more(audit):
    match = re.search(r"\]\((https?://[^)]+)\)", audit.get("description", ""))
    return match.group(1) if match else ""


LCP_CHECKS = {"eagerlyLoaded": "lazy-lcp", "priorityHinted": "lcp-priority", "requestDiscoverable": "lcp-hidden"}


def lcp_checks_failed(audit):
    """Which of the LCP-discovery checks failed: lazy-loaded / no priority hint / not in the HTML."""
    for item in (audit.get("details") or {}).get("items", []) or []:
        if isinstance(item, dict) and item.get("type") == "checklist":
            return [(key, check.get("label", key)) for key, check in item.get("items", {}).items()
                    if key in LCP_CHECKS and check.get("value") is False]
    return []


def time_saved(audit):
    """Lighthouse's own estimate of the time a fix saves, e.g. 'LCP 950 ms, FCP 300 ms' (None if it gives none)."""
    savings = audit.get("metricSavings")
    if not isinstance(savings, dict) or not savings:
        return None
    parts = [f"{k} {v:,.0f} ms" for k, v in savings.items() if k in ("FCP", "LCP", "TBT", "INP") and v >= 50]
    parts += [f"CLS {savings['CLS']:.2f}" for _ in [0] if (savings.get("CLS") or 0) >= 0.01]
    return ", ".join(parts) if parts else "none measurable"


def failing(audit):
    mode = audit.get("scoreDisplayMode")
    return audit.get("score") is not None and mode in ("binary", "numeric", "metricSavings") and audit["score"] < 0.9


def item_lines(audit, page_url, limit=3):
    """Up to `limit` offending files or elements from an audit's details table."""
    lines = []
    details = audit.get("details") or {}
    items = details.get("items") if isinstance(details.get("items"), list) else []
    if items and isinstance(items[0], dict) and items[0].get("type") in ("table", "list"):
        items = items[0].get("items", [])  # insights nest a table inside a list
    for item in items:
        if not isinstance(item, dict):
            continue
        node = item.get("node") if isinstance(item.get("node"), dict) else None
        url = item.get("url") if isinstance(item.get("url"), str) else ""
        size = item.get("totalBytes") or item.get("transferSize") or item.get("wastedBytes")
        part = []
        if url:
            part.append(short_url(url, page_url))
        if isinstance(size, (int, float)) and size > 0:
            part.append(f"{size / 1024:,.0f} KiB")
        if node and node.get("snippet") and not url:
            part.append(clean(node["snippet"], 120))
        if node and node.get("explanation") and audit["id"] == "color-contrast":
            ratio = re.search(r"contrast of ([\d.]+) \(foreground color: (#\w+), background color: (#\w+)", node["explanation"])
            if ratio:
                part.append(f"contrast {ratio.group(1)}:1, text {ratio.group(2)} on {ratio.group(3)}")
        sub = (item.get("subItems") or {}).get("items") or []
        causes = sorted({x["cause"] for x in sub if isinstance(x, dict) and isinstance(x.get("cause"), str)})
        if causes:
            part.append("cause: " + ", ".join(causes))
        if part and " — ".join(part) not in lines:
            lines.append(" — ".join(part))
        if len(lines) >= limit:
            break
    return lines


def evidence(report):
    """The model's input: everything it needs, nothing it doesn't."""
    audits, page_url = report["audits"], report["pagedoctor"]["url"]
    shown_url = re.sub(r"^http://localhost:\d+", "https://" + report["pagedoctor"]["id"].replace("_", "-") + ".example", page_url)
    shown_url = shown_url.replace("/slow/", "/")
    cats = report["categories"]
    value = lambda k: clean(audits[k].get("displayValue", "")) if k in audits else "n/a"
    rating = lambda k: {1: "good"}.get(audits[k]["score"], "poor" if (audits[k]["score"] or 0) < 0.5 else "needs work")

    lines = [f"URL: {shown_url}",
             "Test: Lighthouse, mobile, simulated slow 4G and 4x slower CPU",
             "Good is: LCP under 2.5 s, TBT under 200 ms, CLS under 0.1, server response under 600 ms, "
             "under 1,500 DOM elements",
             f"Scores: Performance {round(cats['performance']['score'] * 100)}/100, "
             f"Accessibility {round(cats['accessibility']['score'] * 100)}/100",
             "Metrics: " + " | ".join(f"{name} {value(k)} ({rating(k)})" for name, k in
                                      [("FCP", "first-contentful-paint"), ("LCP", "largest-contentful-paint"),
                                       ("TBT", "total-blocking-time"), ("CLS", "cumulative-layout-shift"),
                                       ("Speed Index", "speed-index")])]

    lcp = audits.get("lcp-breakdown-insight", {}).get("details", {})
    for item in lcp.get("items", []):
        if item.get("type") == "node" and item.get("snippet"):
            lines.append(f"LCP element: {clean(item['snippet'], 140)}")
        elif item.get("type") == "table":
            parts = [f"{p['label']} {p['duration']:,.0f} ms" for p in item.get("items", []) if "duration" in p]
            if parts:
                lines.append("LCP breakdown: " + ", ".join(parts))

    ttfb = audits.get("server-response-time", {}).get("numericValue")
    dom = audits.get("dom-size-insight", {}).get("details", {}).get("items", [])
    elements = next((i["value"]["value"] for i in dom if i.get("statistic") == "Total elements"), None)
    weight = audits.get("total-byte-weight", {}).get("numericValue")
    page_line = []
    if elements:
        page_line.append(f"{elements:,} DOM elements")
    if weight:
        page_line.append(f"{weight / 1048576:.1f} MiB transferred" if weight >= 1048576
                         else f"{weight / 1024:,.0f} KiB transferred")
    if ttfb is not None:
        page_line.append(f"server response {ttfb:,.0f} ms")
    lines.append("Page: " + ", ".join(page_line))

    flagged = []
    for audit_id in PERF_AUDITS + sorted(a for a in audits if a not in PERF_AUDITS):
        audit = audits.get(audit_id)
        if not audit or audit_id in SKIP or not failing(audit):
            continue
        if audit_id in AUDIT_TO_CAUSE or audit_id in EVIDENCE_ONLY:
            flagged.append((audit_id, "perf", audit))
        elif is_a11y(report, audit_id):
            flagged.append((audit_id, "a11y", audit))

    lines.append("Flagged by Lighthouse:" if flagged else "Flagged by Lighthouse: nothing")
    for audit_id, group, audit in flagged:
        head = f"- [{group}] {audit_id}: {clean(audit['title'], 90)}"
        if audit.get("displayValue"):
            head += f" ({clean(audit['displayValue'], 50)})"
        if group == "perf" and time_saved(audit):
            head += f" [est. time saved: {time_saved(audit)}]"
        lines.append(head)
        if audit_id == "lcp-discovery-insight":
            for _, label in lcp_checks_failed(audit):
                lines.append(f"    failed check: {clean(label, 80)}")
        for item in item_lines(audit, page_url):
            lines.append(f"    {item}")
        if learn_more(audit):
            lines.append(f"    learn more: {learn_more(audit)}")
    facts = {"elements": elements, "ttfb": ttfb, "flagged": [f[0] for f in flagged],
             "metrics": {k: audits[k].get("numericValue") for k in
                         ("largest-contentful-paint", "total-blocking-time", "cumulative-layout-shift", "first-contentful-paint")}}
    return "\n".join(lines), facts


def is_a11y(report, audit_id):
    refs = report["categories"]["accessibility"].get("auditRefs", [])
    return any(r["id"] == audit_id for r in refs)


def diagnose(report, facts, evidence_text):
    """The answer the model should give, written by rules from the evidence."""
    audits = report["audits"]
    m = facts["metrics"]
    found = {}  # cause -> (impact score for ordering, evidence line, link, files)
    small = set()  # causes Lighthouse estimates save no measurable time

    def add(cause, impact, proof, audit_id=None):
        if audit_id not in facts["flagged"]:
            audit_id = None  # only quote files and links the evidence sheet shows
        link = learn_more(audits[audit_id]) if audit_id and audit_id in audits else ""
        files = item_lines(audits[audit_id], report["pagedoctor"]["url"]) if audit_id and audit_id in audits else []
        if cause in found:  # keep the strongest proof, merge files
            old = found[cause]
            files = old[3] + [f for f in files if f not in old[3]]
            if impact <= old[0]:
                found[cause] = (old[0], old[1], old[2] or link, files[:3])
                return
        found[cause] = (impact, proof, link, files[:3])

    disp = lambda k: clean(audits[k].get("displayValue", "")) if k in audits else ""
    for audit_id in facts["flagged"]:
        cause = AUDIT_TO_CAUSE.get(audit_id)
        if not cause or cause in ("long-tasks",):
            continue
        savings = audits[audit_id].get("metricSavings") or {}
        impact = max([v for v in savings.values() if isinstance(v, (int, float))] + [50])
        proof = f"Lighthouse: \"{clean(audits[audit_id]['title'], 80)}\"" + (f" ({disp(audit_id)})" if disp(audit_id) else "")
        if time_saved(audits[audit_id]):
            proof += f", est. time saved: {time_saved(audits[audit_id])}"
        if time_saved(audits[audit_id]) == "none measurable" and cause != "slow-server":
            small.add(cause)
        if audit_id == "lcp-discovery-insight":  # one cause per failed check
            failed = [LCP_CHECKS[key] for key, _ in lcp_checks_failed(audits[audit_id])] or [cause]
            if cause in small:
                small.discard(cause)
                small.update(failed)
            for extra in failed[1:]:
                add(extra, impact, proof, audit_id)
            cause = failed[0]
        if cause == "slow-server" and facts["ttfb"]:
            proof = f"server response {facts['ttfb']:,.0f} ms (aim for under 600 ms)"
            impact = facts["ttfb"]
        lcp_ms = m["largest-contentful-paint"] or 0
        if cause in ("heavy-image", "lazy-lcp", "lcp-priority", "lcp-hidden") and lcp_ms >= 2500 and (savings.get("LCP") or 0) >= 50:
            proof = f"LCP {disp('largest-contentful-paint')} (good is under 2.5 s); " + proof
        # Rank images by Lighthouse's own estimate of the LCP they cost (metricSavings), not by the whole
        # LCP gap: on real sites a slow LCP is often caused by something else (found 2026-12-20).
        if cause == "render-blocking":
            proof = f"FCP {disp('first-contentful-paint')}; " + proof
        add(cause, impact, proof, audit_id)

    # Problems found from the measured metrics themselves are never "low impact".
    tbt = m["total-blocking-time"] or 0
    if tbt >= 200:
        small.discard("long-tasks")
        add("long-tasks", tbt, f"Total Blocking Time {disp('total-blocking-time')} (good is under 200 ms)",
            "bootup-time")
    cls = m["cumulative-layout-shift"] or 0
    if cls >= 0.1:
        # Unsized images explain the shift when Lighthouse flags them; otherwise content was inserted late.
        culprits = " ".join(item_lines(audits["cls-culprits-insight"], report["pagedoctor"]["url"], 5)) \
            if "cls-culprits-insight" in audits else ""
        cause = "unsized-images" if "Unsized image" in culprits else "late-content-shift"
        small.discard(cause)
        add(cause, cls * 10000, f"CLS {disp('cumulative-layout-shift')} (good is under 0.1)",
            "unsized-images" if cause == "unsized-images" else "cls-culprits-insight")
    if facts["elements"] and facts["elements"] > 1500:
        small.discard("large-dom")
        add("large-dom", facts["elements"] / 10, f"{facts['elements']:,} DOM elements (aim for under 1,500)")

    small &= set(found)
    big = sorted(((c, v) for c, v in found.items() if c not in small), key=lambda kv: -kv[1][0])
    perf = big + sorted(((c, v) for c, v in found.items() if c in small), key=lambda kv: -kv[1][0])
    a11y = [a for a in facts["flagged"] if is_a11y(report, a)]
    score_p = round(report["categories"]["performance"]["score"] * 100)
    score_a = round(report["categories"]["accessibility"]["score"] * 100)
    speed = "fast" if score_p >= 90 else "needs work" if score_p >= 50 else "slow"

    out = ["## Verdict",
           f"Performance {score_p}/100 on mobile ({speed}). Accessibility {score_a}/100."]
    if perf:
        name = CAUSES[perf[0][0]][0]
        out.append(f"Biggest problem: {name[0].lower() + name[1:]} [{perf[0][0]}]."
                   + (" Lighthouse estimates fixing it saves little time." if not big else ""))
    elif not a11y:
        out.append("No significant problems found. Keep it this way: check again after big changes.")
    else:
        out.append("Speed is fine; the problems are accessibility issues.")

    if perf:
        out += ["", "## Performance problems (biggest impact first)"]
        detailed = (big or perf[:1])[:DETAIL_LIMIT]
        for n, (cause, (_, proof, link, files)) in enumerate(detailed, 1):
            name, why, fix = CAUSES[cause]
            out.append(f"{n}. **{name}** [{cause}]")
            out.append(f"   Evidence: {proof}.")
            for f in files[:2]:
                out.append(f"   - {f}")
            out.append(f"   Why it matters: {why}")
            out.append(f"   Fix: {fix}")
            if link:
                out.append(f"   Learn more: {link}")
        rest_big = [c for c, _ in big[DETAIL_LIMIT:]]
        rest_small = [c for c, _ in perf if c in small and c not in dict(detailed)]
        if rest_big:
            out.append("Also flagged: " + "; ".join(f"{CAUSES[c][0].lower()} [{c}]" for c in rest_big) + ".")
        if rest_small:
            out.append("Low impact (Lighthouse estimates no measurable time saved): "
                       + "; ".join(f"{CAUSES[c][0].lower()} [{c}]" for c in rest_small) + ".")
    if a11y:
        out += ["", "## Accessibility problems"]
        for n, audit_id in enumerate(a11y[:DETAIL_LIMIT], 1):
            name, fix = A11Y.get(audit_id, (clean(audits[audit_id]["title"], 90), "See the learn-more link for how to fix it."))
            out.append(f"{n}. **{name}** [{audit_id}]")
            for f in item_lines(audits[audit_id], report["pagedoctor"]["url"], 2):
                out.append(f"   - {f}")
            out.append(f"   Fix: {fix}")
            if learn_more(audits[audit_id]):
                out.append(f"   Learn more: {learn_more(audits[audit_id])}")
        if len(a11y) > DETAIL_LIMIT:
            out.append("Also flagged: " + "; ".join(
                f"{A11Y.get(r, (clean(audits[r]['title'], 60),))[0].lower()} [{r}]" for r in a11y[DETAIL_LIMIT:]) + ".")

    fine = [label for label, k, good in [("LCP", "largest-contentful-paint", 2500), ("TBT", "total-blocking-time", 200),
                                         ("CLS", "cumulative-layout-shift", 0.1)]
            if m[k] is not None and m[k] < good]
    if fine:
        out += ["", "## Already good", ", ".join(f"{label} {disp(k)}" for label, k in
                                                [("LCP", "largest-contentful-paint"), ("TBT", "total-blocking-time"),
                                                 ("CLS", "cumulative-layout-shift")] if label in fine) + "."]
    return "\n".join(out), [c for c, _ in perf], a11y


def split_of(page_id):
    bucket = int(hashlib.sha1(page_id.encode()).hexdigest(), 16) % 10
    return "test" if bucket == 0 else "valid" if bucket == 1 else "train"


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    writers = {name: open(OUT_DIR / f"{name}.jsonl", "w", encoding="utf-8")
               for name in ("train", "valid", "test", "test_real")}
    labels = open(OUT_DIR / "labels.jsonl", "w", encoding="utf-8")
    counts = {name: 0 for name in writers}
    for path in sorted(LHR_DIR.glob("*.json")):
        if path.name.startswith("cli_"):  # reports from doctor.py runs are not part of the dataset
            continue
        if path.name.endswith(".raw.json"):
            continue
        report = json.loads(path.read_text(encoding="utf-8"))
        page_id = report["pagedoctor"]["id"]
        text, facts = evidence(report)
        answer, perf, a11y = diagnose(report, facts, text)
        split = "test_real" if page_id.startswith("real_") else split_of(page_id)
        row = {"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text},
                            {"role": "assistant", "content": answer}]}
        writers[split].write(json.dumps(row, ensure_ascii=False) + "\n")
        labels.write(json.dumps({"id": page_id, "split": split, "perf": perf, "a11y": a11y}) + "\n")
        counts[split] += 1
    for w in writers.values():
        w.close()
    labels.close()
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
