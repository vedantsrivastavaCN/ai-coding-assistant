"""Tests for the page doctor's evidence sheet, diagnosis rules and scoring."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pagedoctor"))

from build_dataset import diagnose, evidence  # noqa: E402
from evaluate import score  # noqa: E402


def audit(id, score, title, display="", numeric=None, items=None, savings=None, desc=""):
    return {"id": id, "score": score, "scoreDisplayMode": "metricSavings" if savings else "numeric",
            "title": title, "displayValue": display, "numericValue": numeric, "description": desc,
            "metricSavings": savings, "details": {"type": "table", "items": items or []}}


def fake_report():
    audits = {
        "first-contentful-paint": audit("first-contentful-paint", 1, "FCP", "0.8 s", 800),
        "largest-contentful-paint": audit("largest-contentful-paint", 0.1, "LCP", "9.1 s", 9100),
        "total-blocking-time": audit("total-blocking-time", 0.2, "TBT", "1,200 ms", 1200),
        "cumulative-layout-shift": audit("cumulative-layout-shift", 1, "CLS", "0", 0),
        "speed-index": audit("speed-index", 1, "SI", "1.0 s", 1000),
        "server-response-time": audit("server-response-time", 1, "TTFB", numeric=20),
        "image-delivery-insight": audit(
            "image-delivery-insight", 0, "Improve image delivery", "Est savings of 4,000 KiB",
            items=[{"url": "http://localhost:8900/hero.jpg", "totalBytes": 4096000}], savings={"LCP": 6000},
            desc="[Learn more](https://developer.chrome.com/docs/performance/insights/image-delivery)"),
        "image-alt": audit("image-alt", 0, "Images have no alt",
                           items=[{"node": {"type": "node", "snippet": '<img src="a.png">'}}],
                           desc="[x](https://dequeuniversity.com/rules/axe/4.14/image-alt)"),
    }
    return {"audits": audits, "pagedoctor": {"id": "syn_0001", "url": "http://localhost:8900/p/syn_0001.html"},
            "categories": {"performance": {"score": 0.4}, "accessibility": {"score": 0.9,
                                                                            "auditRefs": [{"id": "image-alt"}]}}}


def test_evidence_lists_flagged_checks_with_files_and_links():
    text, facts = evidence(fake_report())
    assert "image-delivery-insight" in text and "/hero.jpg" in text
    assert "https://developer.chrome.com/docs/performance/insights/image-delivery" in text
    assert facts["flagged"] == ["image-delivery-insight", "image-alt"]


def test_diagnosis_ranks_causes_and_uses_only_evidence_numbers():
    report = fake_report()
    text, facts = evidence(report)
    answer, perf, a11y = diagnose(report, facts, text)
    assert perf == ["heavy-image", "long-tasks"]  # 6,000 ms LCP savings beats 1,200 ms TBT
    assert a11y == ["image-alt"]
    result = score(answer, text, {"perf": perf, "a11y": a11y})
    assert result["numbers_invented"] == 0 and result["urls_invented"] == 0
    assert result["perf_fn"] == 0 and result["top1_ok"] == 1


def test_score_catches_invented_numbers_and_wrong_tags():
    text, _ = evidence(fake_report())
    bad = "## Verdict\nBiggest problem: x [large-dom].\n\n## Performance problems\n1. **DOM** [large-dom]\n   LCP 3.3 s"
    result = score(bad, text, {"perf": ["heavy-image"], "a11y": []})
    assert result["perf_fp"] == 1 and result["perf_fn"] == 1
    assert result["numbers_invented"] == 1 and result["top1_ok"] == 0


def test_slow_lcp_is_not_blamed_on_images_lighthouse_says_cost_nothing():
    # Real-site case found 2026-12-20: LCP is slow, images are flagged, but Lighthouse estimates the
    # image fix saves 0 ms of LCP, so the long JavaScript tasks are the bigger problem.
    report = fake_report()
    report["audits"]["image-delivery-insight"]["metricSavings"] = {"LCP": 0}
    text, facts = evidence(report)
    _, perf, _ = diagnose(report, facts, text)
    assert perf[0] == "long-tasks"


def test_evidence_shows_lighthouse_time_saved_estimate():
    text, _ = evidence(fake_report())
    assert "[est. time saved: LCP 6,000 ms]" in text


def test_problem_with_no_measurable_saving_goes_on_the_low_impact_line():
    report = fake_report()
    report["audits"]["image-delivery-insight"]["metricSavings"] = {"LCP": 0, "FCP": 0}
    text, facts = evidence(report)
    answer, perf, _ = diagnose(report, facts, text)
    assert "est. time saved: none measurable" in text
    assert perf == ["long-tasks", "heavy-image"]
    assert "Biggest problem: long JavaScript tasks" in answer
    low = [line for line in answer.splitlines() if line.startswith("Low impact")]
    assert low and "[heavy-image]" in low[0] and "**Images are much bigger" not in answer


def test_each_failed_lcp_check_becomes_its_own_cause():
    report = fake_report()
    report["audits"]["lcp-discovery-insight"] = audit(
        "lcp-discovery-insight", 0, "LCP request discovery", savings={"LCP": 400},
        desc="[x](https://developer.chrome.com/docs/performance/insights/lcp-discovery)")
    report["audits"]["lcp-discovery-insight"]["details"] = {"type": "list", "items": [{"type": "checklist", "items": {
        "priorityHinted": {"label": "fetchpriority=high should be applied", "value": False},
        "requestDiscoverable": {"label": "Request is discoverable in initial document", "value": True},
        "eagerlyLoaded": {"label": "LCP resources shouldn't use loading=lazy", "value": False}}}]}
    text, facts = evidence(report)
    _, perf, _ = diagnose(report, facts, text)
    assert "failed check: fetchpriority=high should be applied" in text
    assert {"lazy-lcp", "lcp-priority"} <= set(perf) and "lcp-hidden" not in perf


def test_score_catches_invented_file_paths():
    text, _ = evidence(fake_report())
    answer = "## Verdict\nx\n\n## Performance problems\n1. **Images** [heavy-image]\n   - /hero.jpg — 4,000 KiB\n   - /made/up.js — 3 KiB"
    result = score(answer, text, {"perf": ["heavy-image"], "a11y": []})
    assert result["paths"] == 2 and result["paths_invented"] == 1
