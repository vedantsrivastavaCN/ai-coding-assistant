"""
Score a model's diagnoses against the known answers.

For every test page the model reads the evidence sheet and writes a
diagnosis. We then check, automatically:
    found       which problems it named (by [tag]) vs the correct ones
                -> precision, recall, F1 for performance and accessibility
    top-1       did it pick the right biggest problem?
    grounded    every number and link it wrote also appears in the evidence
                (an invented "LCP 3.2 s" or a made-up URL counts as a hallucination)
    format      it used the expected sections

Two prompts:
    --prompt short  the one-line instruction the fine-tuned model was trained with
    --prompt full   a long instruction with the exact format and every tag listed
                    (the fairest test for a model that was NOT fine-tuned)

Usage (from the repo root):
    .venv-mlx/bin/python pagedoctor/evaluate.py --model mlx-community/Qwen3-1.7B-4bit --prompt full --name base-1.7b
    .venv-mlx/bin/python pagedoctor/evaluate.py --model mlx-community/Qwen3-1.7B-4bit --adapter pagedoctor/adapters/qwen3-1.7b --name tuned-1.7b
"""

import argparse
import json
import re
import time
from pathlib import Path

from build_dataset import A11Y, CAUSES, SYSTEM

HERE = Path(__file__).resolve().parent
SFT = HERE / "data" / "sft"
RESULTS = HERE / "results"

FULL_PROMPT = SYSTEM + """

Write the answer in exactly this format (leave out sections that are empty):

## Verdict
Performance <score>/100 on mobile (fast|needs work|slow). Accessibility <score>/100.
Biggest problem: <name> [<id>].

## Performance problems (biggest impact first)
1. **<problem name>** [<id>]
   Evidence: <the numbers from the evidence that prove it>.
   Why it matters: <one sentence>
   Fix: <concrete fix>
   Learn more: <the learn-more link from the evidence>

Also flagged: <any further performance problems, each as name [id]>.

## Accessibility problems
1. **<problem name>** [<lighthouse rule id, e.g. image-alt>]
   Fix: <concrete fix>
   Learn more: <link from the evidence>

Also flagged: <any further accessibility problems, each as name [rule id]>.

## Already good
<metrics that are already fine>.

Explain at most 5 problems per section in detail; put the rest on the "Also flagged" line.
Problems where Lighthouse's "est. time saved" is "none measurable" go on one line:
Low impact (Lighthouse estimates no measurable time saved): <name> [id]; <name> [id].

Performance ids you may use: """ + ", ".join(CAUSES) + """.
Rules of thumb: TBT of 200 ms or more means [long-tasks]; CLS of 0.1 or more means layout shift
([unsized-images] if the cause is an unsized image, otherwise [late-content-shift]); more than 1,500
DOM elements means [large-dom]; a server response over 600 ms means [slow-server]."""

# Lenient matching: credit a model that names a problem in its own words or by
# Lighthouse's audit id, even if it doesn't use our [tag]. Fair to untuned models.
KEYWORDS = {
    "slow-server": ["document-latency", "server response", "time to first byte", "ttfb", "slow server"],
    "render-blocking": ["render-blocking", "render blocking"],
    "heavy-image": ["image-delivery", "image delivery", "oversized image", "image is too large", "large image", "compress", "resize"],
    "lazy-lcp": ["lazy-load", "lazy load", 'loading="lazy"', "lazy-loaded"],
    "lcp-priority": ["fetchpriority", "priority hint"],
    "lcp-hidden": ["not in the html", "not discoverable", 'rel="preload" as="image"'],
    "long-tasks": ["long task", "long-task", "total blocking time", "bootup-time", "main thread", "main-thread", "tbt"],
    "unused-js": ["unused javascript", "unused-javascript", "unused js"],
    "unused-css": ["unused css", "unused-css"],
    "unsized-images": ["unsized", "width and height", "explicit width"],
    "late-content-shift": ["layout shift", "cls-culprits", "inserted above", "pushes the page down"],
    "large-dom": ["dom size", "dom elements", "dom-size", "large dom", "excessive dom"],
}

TAG = re.compile(r"\[([a-z0-9-]+)\]")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?\s?(?:ms|s|KiB|MiB|/100)\b")
URL = re.compile(r"https?://[^\s)>\]]+")


def section(text, title):
    match = re.search(rf"## {title}[^\n]*\n(.*?)(?=\n## |\Z)", text, re.S)
    return match.group(1) if match else ""


def tags(text):
    return set(TAG.findall(text))


def score(output, evidence, label):
    """Compare one answer with the known problems. Returns a dict of counts."""
    perf_said = tags(section(output, "Performance problems")) & set(CAUSES)
    a11y_said = tags(section(output, "Accessibility problems"))
    perf_true, a11y_true = set(label["perf"]), set(label["a11y"])
    verdict = section(output, "Verdict")
    first = TAG.search(verdict.split("Biggest problem", 1)[-1]) if "Biggest problem" in verdict else None
    problems = re.sub(r"## Already good.*", "", output, flags=re.S).lower()
    perf_named = {c for c, words in KEYWORDS.items() if any(w in problems for w in words)} | perf_said
    a11y_named = {r for r in A11Y if re.search(rf"(?<![\w-]){r}(?![\w-])", problems)} | a11y_said
    perf_known = perf_true & set(KEYWORDS)  # lenient score only covers causes it has keywords for
    numbers = [n.replace(" ", "") for n in NUMBER.findall(output)]
    plain_evidence = evidence.replace(" ", "")
    urls = [u.rstrip(".,") for u in URL.findall(output)]
    # File lines like "   - /static/app.js — 40 KiB" must name a file the evidence shows (found 2026-12-20:
    # a model blended two real paths into one that doesn't exist, which the URL check missed).
    paths = [p.split("…")[0] for p in re.findall(r"^\s+- (/[^\s]+)", output, re.M)]
    return {
        "perf_tp": len(perf_said & perf_true), "perf_fp": len(perf_said - perf_true), "perf_fn": len(perf_true - perf_said),
        "a11y_tp": len(a11y_said & a11y_true), "a11y_fp": len(a11y_said - a11y_true), "a11y_fn": len(a11y_true - a11y_said),
        "perf_lenient_tp": len(perf_named & perf_known), "perf_lenient_fp": len((perf_named & set(KEYWORDS)) - perf_true),
        "perf_lenient_fn": len(perf_known - perf_named),
        "a11y_lenient_tp": len(a11y_named & a11y_true), "a11y_lenient_fp": len((a11y_named & set(A11Y)) - a11y_true),
        "a11y_lenient_fn": len(a11y_true - a11y_named),
        "top1_ok": int((first.group(1) if first else None) == (label["perf"][0] if label["perf"] else None)),
        "numbers": len(numbers), "numbers_invented": sum(n not in plain_evidence for n in numbers),
        "urls": len(urls), "urls_invented": sum(u not in evidence for u in urls),
        "paths": len(paths), "paths_invented": sum(p not in evidence for p in paths),
        "format_ok": int(output.lstrip().startswith("## Verdict")),
    }


def summarize(rows):
    total = lambda k: sum(r[k] for r in rows)
    f1 = lambda tp, fp, fn: 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else 1.0
    pct = lambda a, b: round(100 * a / b, 1) if b else 0.0
    return {
        "pages": len(rows),
        "perf_precision": pct(total("perf_tp"), total("perf_tp") + total("perf_fp")),
        "perf_recall": pct(total("perf_tp"), total("perf_tp") + total("perf_fn")),
        "perf_f1": round(100 * f1(total("perf_tp"), total("perf_fp"), total("perf_fn")), 1),
        "a11y_f1": round(100 * f1(total("a11y_tp"), total("a11y_fp"), total("a11y_fn")), 1),
        "perf_f1_lenient": round(100 * f1(total("perf_lenient_tp"), total("perf_lenient_fp"), total("perf_lenient_fn")), 1),
        "a11y_f1_lenient": round(100 * f1(total("a11y_lenient_tp"), total("a11y_lenient_fp"), total("a11y_lenient_fn")), 1),
        "top1_accuracy": pct(total("top1_ok"), len(rows)),
        "invented_numbers_pct": pct(total("numbers_invented"), total("numbers")),
        "invented_urls_pct": pct(total("urls_invented"), total("urls")),
        "invented_paths_pct": pct(sum(r.get("paths_invented", 0) for r in rows), sum(r.get("paths", 0) for r in rows)),
        "format_ok_pct": pct(total("format_ok"), len(rows)),
    }


def rescore(split, name, examples, labels):
    """Score saved answers again, e.g. after the reference rules change. No model needed."""
    path = RESULTS / split / f"{name}.jsonl"
    saved = {r["id"]: r for r in map(json.loads, open(path, encoding="utf-8"))}
    rows, lines = [], []
    for ex, label in zip(examples, labels):
        if label["id"] not in saved:  # older runs were on a smaller test set
            continue
        old = saved[label["id"]]
        row = score(old["output"], ex["messages"][1]["content"], label)
        rows.append(row)
        lines.append(json.dumps({"id": label["id"], "expected": {"perf": label["perf"], "a11y": label["a11y"]},
                                 "scores": row, "output": old["output"]}, ensure_ascii=False))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    all_path = RESULTS / split / "summary.json"
    everything = json.loads(all_path.read_text(encoding="utf-8"))
    everything[name] = everything[name] | summarize(rows)
    all_path.write_text(json.dumps(everything, indent=2))
    print(name, split, json.dumps(summarize(rows)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="MLX model; required unless --rescore or --server")
    parser.add_argument("--adapter")
    parser.add_argument("--server", help="llama.cpp server URL (GGUF model) instead of MLX")
    parser.add_argument("--name", required=True, help="label for this run, e.g. tuned-1.7b")
    parser.add_argument("--prompt", choices=["short", "full"], default="short")
    parser.add_argument("--split", default="test", help="test (synthetic) or test_real (real websites)")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--max-tokens", type=int, default=1400)
    parser.add_argument("--rescore", action="store_true",
                        help="re-score saved answers in results/<split>/<name>.jsonl against the current labels")
    args = parser.parse_args()

    examples = [json.loads(line) for line in open(SFT / f"{args.split}.jsonl", encoding="utf-8")]
    labels = {}
    for line in open(SFT / "labels.jsonl", encoding="utf-8"):
        row = json.loads(line)
        labels.setdefault(row["split"], []).append(row)
    labels = labels[args.split]
    if args.limit:
        examples, labels = examples[: args.limit], labels[: args.limit]
    if args.rescore:
        return rescore(args.split, args.name, examples, labels)

    system = FULL_PROMPT if args.prompt == "full" else SYSTEM
    if args.server:
        from server_model import ask
        started, outputs = time.time(), []
        for ex in examples:
            outputs.append(ask(args.server, system, ex["messages"][1]["content"], args.max_tokens))
            print(f"{len(outputs)}/{len(examples)} answered", flush=True)
        return save(args, examples, labels, outputs, time.time() - started)

    from mlx_lm import batch_generate, load  # imported here so the scoring code works without MLX

    model, tokenizer = load(args.model, adapter_path=args.adapter)
    prompts = [tokenizer.apply_chat_template(
        [{"role": "system", "content": system}, {"role": "user", "content": ex["messages"][1]["content"]}],
        add_generation_prompt=True, enable_thinking=False, tokenize=False) for ex in examples]
    prompts = [tokenizer.encode(p, add_special_tokens=False) for p in prompts]  # batch_generate wants token ids

    started, outputs = time.time(), []
    for i in range(0, len(prompts), args.batch):
        result = batch_generate(model, tokenizer, prompts[i: i + args.batch], max_tokens=args.max_tokens, verbose=False)
        outputs += [re.sub(r"<think>.*?</think>", "", t, flags=re.S).strip() for t in result.texts]
        print(f"{len(outputs)}/{len(prompts)} answered", flush=True)
    save(args, examples, labels, outputs, time.time() - started)


def save(args, examples, labels, outputs, seconds):
    out_dir = RESULTS / args.split
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    with open(out_dir / f"{args.name}.jsonl", "w", encoding="utf-8") as file:
        for ex, label, output in zip(examples, labels, outputs):
            row = score(output, ex["messages"][1]["content"], label)
            rows.append(row)
            file.write(json.dumps({"id": label["id"], "expected": {"perf": label["perf"], "a11y": label["a11y"]},
                                   "scores": row, "output": output}, ensure_ascii=False) + "\n")
    summary = summarize(rows) | {"model": args.server or args.model, "adapter": args.adapter, "prompt": args.prompt,
                                 "seconds_per_page": round(seconds / max(len(rows), 1), 1)}
    all_path = out_dir / "summary.json"
    everything = json.loads(all_path.read_text(encoding="utf-8")) if all_path.exists() else {}
    everything[args.name] = summary
    all_path.write_text(json.dumps(everything, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
