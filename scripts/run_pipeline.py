"""
Run crawled pages through the dataset pipeline.

Reads datasets/crawl_index/<name>.jsonl, loads each raw page from
datasets/raw/<name>/, and writes the results to datasets/final/<name>/
(accepted.jsonl, rejected.jsonl, stats.json).

Usage (from the repo root):
    .venv/bin/python scripts/run_pipeline.py --name mdn_smoke
"""

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dataset.writer import DatasetWriter
from pipeline.dataset_pipeline import DatasetPipeline
from pipeline.quality_filter import QualityFilter

DATASETS = ROOT / "datasets"


def read_index(name):
    """Return the crawl index entries, one dict per saved page."""
    with open(DATASETS / "crawl_index" / f"{name}.jsonl", encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def read_html(path):
    """
    Read a raw page and undo Latin-1 mojibake.

    When a server sends no charset, requests decodes UTF-8 bytes as
    Latin-1, so "—" is saved as "â\\x80\\x94". Encoding back to Latin-1
    recovers the real bytes. Pages that were decoded correctly fail
    this round trip and are returned unchanged.
    """
    html = path.read_text(encoding="utf-8")
    try:
        return html.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return html


def run(name):
    """Process every page of a crawl and return the run statistics."""
    out_dir = DATASETS / "final" / name
    for filename in ("accepted.jsonl", "rejected.jsonl", "stats.json"):
        (out_dir / filename).unlink(missing_ok=True)

    accepted = DatasetWriter(out_dir, "accepted.jsonl")
    rejected = DatasetWriter(out_dir, "rejected.jsonl")
    accepted.filepath.touch()  # both files exist even when one stays empty
    rejected.filepath.touch()
    pipeline = DatasetPipeline(accepted, rejected, QualityFilter())

    start = time.time()
    reasons = Counter({"Duplicate document.": 0})
    accepted_words = 0

    for entry in read_index(name):
        html = read_html(DATASETS / "raw" / name / entry["html_file"])
        document = pipeline.process(entry["url"], html)
        reasons.update(document["policy"]["reasons"])
        if document["policy"]["accepted"]:
            accepted_words += document["quality"]["metrics"]["words"]

    kept = accepted.get_document_count()
    stats = {
        "dataset": name,
        "pages_processed": kept + rejected.get_document_count(),
        "accepted": kept,
        "rejected": rejected.get_document_count(),
        "rejection_reasons": dict(reasons.most_common()),
        "avg_words_per_accepted": round(accepted_words / kept) if kept else 0,
        "total_words_accepted": accepted_words,
        "runtime_seconds": round(time.time() - start, 2),
    }
    (out_dir / "stats.json").write_text(json.dumps(stats, indent=4), encoding="utf-8")
    return stats


def print_summary(stats):
    """Print the run statistics in a short readable form."""
    print(f"Dataset:          {stats['dataset']}")
    print(f"Pages processed:  {stats['pages_processed']}")
    print(f"Accepted:         {stats['accepted']}")
    print(f"Rejected:         {stats['rejected']}")
    print("Rejection reasons (a page can have more than one):")
    for reason, count in stats["rejection_reasons"].items():
        print(f"  - {reason.rstrip('.')}: {count}")
    print(f"Avg words/doc:    {stats['avg_words_per_accepted']}")
    print(f"Total words:      {stats['total_words_accepted']}")
    print(f"Runtime:          {stats['runtime_seconds']}s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Turn crawled HTML into accepted/rejected JSONL.")
    parser.add_argument("--name", required=True, help="Dataset name used for the crawl.")
    print_summary(run(parser.parse_args().name))
