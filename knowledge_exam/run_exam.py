"""
Ask a local MLX model every exam question, closed-book or with retrieved docs (RAG).

    .venv-mlx/bin/python knowledge_exam/run_exam.py --model mlx-community/Qwen3-1.7B-4bit --mode closed
    .venv-mlx/bin/python knowledge_exam/run_exam.py --model mlx-community/Qwen3-1.7B-4bit --mode rag

Writes knowledge_exam/results/<model>[_<adapter>]_<mode>[_limitN].jsonl and refreshes
results/summary.json + summary.md from every results file in that folder.
"""

import argparse
import json
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
SYSTEM = "You are an expert in JavaScript and React. Reply with only the API name, nothing else."
PREFIXES = re.compile(r"^(react|reactdom|react-dom(/\w+)?|window|globalthis)\.", re.I)


def normalize(name):
    """Make an API name comparable: no backticks, <>, trailing (), prefixes or case."""
    name = re.sub(r"[`*\"'<>/]|\(\s*\)|[.,:;]+$", "", name.strip())
    name = PREFIXES.sub("", name.strip())
    return name.replace(".prototype.", ".").lower()


def aliases(answer):
    """Accepted spellings: Array.prototype.toSorted -> array.tosorted, tosorted."""
    full = normalize(answer)
    accepted = {full}
    if ".prototype." in answer:
        accepted.add(full.split(".")[-1])
    return accepted


def is_correct(reply, answer):
    """Correct if any word on the reply's first line (max 6 words) is the API name."""
    lines = reply.strip().splitlines() or [""]
    words = lines[0].split()[:6]
    return any(normalize(w) in aliases(answer) for w in words) or normalize(lines[0]) in aliases(answer)


def build_prompt(tokenizer, q, docs):
    user = q["question"] + "\nReply with only the API name."
    if docs:
        context = "\n\n".join(f"[{i}] {d['url']}\n{d['text']}" for i, d in enumerate(docs, 1))
        user = f"Documentation excerpts:\n{context}\n\n{user}"
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    return tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=False,
                                         enable_thinking=False)


def summarize():
    """Recompute accuracy per results file and write summary.json + summary.md."""
    rows = []
    for path in sorted(RESULTS.glob("*.jsonl")):
        res = [json.loads(line) for line in open(path, encoding="utf-8")]
        row = {"run": path.stem, "n": len(res)}
        for label, keep in [("new", lambda r: r["era"] == "new"), ("old", lambda r: r["era"] == "old"),
                            ("react_new", lambda r: r["source"] == "react" and r["era"] == "new"),
                            ("react_old", lambda r: r["source"] == "react" and r["era"] == "old"),
                            ("js_new", lambda r: r["source"] == "mdn" and r["era"] == "new"),
                            ("js_old", lambda r: r["source"] == "mdn" and r["era"] == "old")]:
            part = [r for r in res if keep(r)]
            row[label] = {"correct": sum(r["correct"] for r in part), "n": len(part)}
        hits = [r["source_retrieved"] for r in res if r.get("source_retrieved") is not None]
        row["source_page_retrieved"] = {"hits": sum(hits), "n": len(hits)}
        ctx = [r["answer_in_context"] for r in res if r.get("answer_in_context") is not None]
        row["answer_in_context"] = {"hits": sum(ctx), "n": len(ctx)}
        rows.append(row)
    (RESULTS / "summary.json").write_text(json.dumps(rows, indent=2))

    def cell(c):
        return f"{100 * c['correct'] / c['n']:.0f}% ({c['correct']}/{c['n']})" if c["n"] else "-"
    lines = ["# Knowledge exam results", "",
             "| run | new APIs | old APIs | React new | React old | JS new | JS old | source page in top-3 | answer name in top-3 |",
             "|---|---|---|---|---|---|---|---|---|"]
    def rate(h):
        return f"{100 * h['hits'] / h['n']:.0f}%" if h["n"] else "-"
    for r in rows:
        lines.append(f"| {r['run']} | " + " | ".join(cell(r[k]) for k in
                     ["new", "old", "react_new", "react_old", "js_new", "js_old"])
                     + f" | {rate(r['source_page_retrieved'])} | {rate(r['answer_in_context'])} |")
    lines += ["", "Runs ending in `_limitN` are partial (first N questions only)."]
    (RESULTS / "summary.md").write_text("\n".join(lines) + "\n")
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--adapter", default=None, help="LoRA adapter folder (optional)")
    ap.add_argument("--mode", choices=["closed", "rag"], required=True)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--max-tokens", type=int, default=40)
    args = ap.parse_args()

    from mlx_lm import generate, load  # imported here so summarize() works without MLX
    exam = [json.loads(line) for line in open(HERE / "exam.jsonl", encoding="utf-8")][:args.limit]
    index = None
    if args.mode == "rag":
        from retrieve import load_index, search
        index = load_index()
    model, tokenizer = load(args.model, adapter_path=args.adapter)

    name = args.model.split("/")[-1] + (f"_{Path(args.adapter).name}" if args.adapter else "")
    name += f"_{args.mode}" + (f"_limit{args.limit}" if args.limit else "")
    RESULTS.mkdir(exist_ok=True)
    start, correct = time.time(), 0
    with open(RESULTS / f"{name}.jsonl", "w", encoding="utf-8") as out:
        for i, q in enumerate(exam, 1):
            docs = search(index, q["question"].split('"', 1)[1], remove=q["source_sentence"]) if index else []
            reply = generate(model, tokenizer, build_prompt(tokenizer, q, docs), max_tokens=args.max_tokens)
            reply = re.sub(r"<think>.*?(</think>|$)", "", reply, flags=re.S).strip()
            ok = is_correct(reply, q["answer"])
            correct += ok
            out.write(json.dumps({
                "id": q["id"], "source": q["source"], "era": q["era"], "answer": q["answer"],
                "reply": reply, "correct": ok, "retrieved": [d["url"] for d in docs],
                "source_retrieved": (q["url"] in [d["url"] for d in docs]) if index else None,
                "answer_in_context": any(q["answer"].split(".")[-1] in d["text"] for d in docs) if index else None,
            }) + "\n")
            print(f"[{i}/{len(exam)}] {'OK ' if ok else 'BAD'} {q['era']:3} {q['answer']:<30} <- {reply[:50]!r}")
    print(f"{name}: {correct}/{len(exam)} correct in {time.time() - start:.0f}s\n")
    print("\n".join(summarize()))


if __name__ == "__main__":
    main()
