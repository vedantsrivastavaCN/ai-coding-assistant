"""
Build a LoRA training set from the same React + MDN API pages the exam uses.

For every single-API page (new and old era) it makes 2-6 chat pairs:
  explain  "Explain the JavaScript API `X`."            -> description, syntax, parameters, returns
  signature "What are the parameters and return value of `X`?" -> syntax, parameters, returns
  example  "Show a short example that uses ... `X`."      -> the page's first short code example
  recall   'Which JavaScript API is described here? "..."' -> `X`  (other sentences, masked like the exam)

No-leak rule: the intro sentence of every API page (which is what exam questions are built
from) is never used, and neither is any sentence that nearly matches an exam question.
Writes knowledge_exam/sft/{train,valid}.jsonl. Run with the crawler venv, AFTER build_exam.py:
    .venv/bin/python knowledge_exam/build_docs_sft.py
"""

import hashlib
import json
import random
import re
from collections import Counter
from pathlib import Path

from bs4 import BeautifulSoup

from build_exam import ROOT, SENTENCE_END, api_info, clean, mask, read_html
from run_exam import SYSTEM

OUT = Path(__file__).resolve().parent
MAX_PAIRS, MAX_RECALL, MAX_TOKENS = 6000, 3, 700
SKIP_SECTIONS = re.compile(r"specification|browser compat|see also|troubleshoot|caveats|pitfall", re.I)
EXPLAIN_SYSTEM = "You are an expert in JavaScript and React."


def words(text):
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def sentences(text):
    return [s for s in SENTENCE_END.split(text) if len(s.split()) >= 5 and not s.endswith(":")
            and not re.search(r"last modified|MDN contributors|See more examples|Edit this page", s)]


def page_parts(soup):
    """Walk the article in order: prose sentences per section, code blocks per section."""
    root = soup.find("article") or soup.find("main") or soup
    for tag in root.select("script, style, svg, nav, button, details, aside, table, .notecard, "
                           ".expandable-callout"):
        tag.decompose()
    prose, code, levels = [], [], {}
    for el in root.find_all(["h2", "h3", "h4", "p", "dt", "dd", "li", "pre"]):
        heading = " / ".join(levels[k] for k in sorted(levels))
        if el.name in ("h2", "h3", "h4"):
            levels = {k: v for k, v in levels.items() if k < el.name} | {el.name: clean(el.get_text(" "))}
        elif SKIP_SECTIONS.search(heading) or el.find_parent("pre"):
            continue
        elif el.name == "pre":
            lines = el.select(".cm-line")  # react.dev puts each code line in its own div
            code.append((heading, "\n".join(l.get_text() for l in lines) if lines else el.get_text().strip("\n")))
        elif el.name == "dd" and prose and prose[-1][1] == "dt":  # MDN parameter: "name: description"
            prose[-1] = (heading, "dd", prose[-1][2] + ": " + clean(el.get_text(" ")))
        elif el.name != "li" or not el.find(["p", "ul"]):
            prose.append((heading, el.name, clean(el.get_text(" "))))
    return prose, code


def allowed(sentence, forbidden, exam_words):
    """False if the sentence is an API intro sentence or looks like an exam question."""
    if sentence in forbidden:
        return False
    w = words(sentence)
    return all(len(w & e) / len(w | e) < 0.8 for e in exam_words)


def pairs_for_page(info, prose, code, forbidden, exam_words):
    """All chat pairs (as (type, messages)) for one API page."""
    name, lib, out = info["name"], info["lib"], []
    items = [(h, kind, [s for s in sentences(text) if allowed(s, forbidden, exam_words)])
             for h, kind, text in prose]
    ok = [(h, kind, s) for h, kind, sents in items for s in sents]
    desc = list(dict.fromkeys(s for h, kind, s in ok
                              if kind == "p" and not re.search(r"syntax|param|return|exception", h, re.I)))
    params = [sents[0] for h, kind, sents in items
              if sents and re.search(r"param", h, re.I) and kind in ("dd", "li")]
    returns = [s for h, kind, s in ok if kind == "p" and re.search(r"(^|/ )returns?\b|return value", h, re.I)]
    syntax = next((c for h, c in code if not h or re.search(r"^(syntax|reference)", h, re.I)), "")
    example = next((c for h, c in code if re.search(r"^(examples?|usage)\b", h, re.I)
                    and name.split(".")[-1] in c and len(c.splitlines()) <= 20 and len(c) <= 900), "")
    text, budget = [f"`{name}` ({lib}):"], 170
    for s in desc[:6]:
        if budget - len(s.split()) < 60:
            break
        text.append(s)
        budget -= len(s.split())
    answer = " ".join(text)
    if syntax and len(syntax) < 300:
        answer += f"\n\nSyntax:\n```js\n{syntax}\n```"
    signature = ""
    if params:
        signature += "\n\nParameters:\n" + "\n".join(f"- {p}" for p in params[:4])
    if returns:
        signature += f"\n\nReturns: {returns[0]}"
    if len((answer + signature).split()) >= 40:
        out.append(("explain", EXPLAIN_SYSTEM, f"Explain the {lib} API `{name}`.", answer + signature))
    if signature and syntax and len(syntax) < 300:
        out.append(("signature", EXPLAIN_SYSTEM, f"What are the parameters and return value of the "
                    f"{lib} API `{name}`?", f"```js\n{syntax}\n```" + signature))
    if example:
        out.append(("example", EXPLAIN_SYSTEM, f"Show a short example that uses the {lib} API `{name}`.",
                    f"```js\n{example}\n```"))
    recall = []
    for h, kind, s in ok:
        masked = mask(s, info["names"])
        if masked and len(masked.split()) >= 6 and masked not in recall:
            recall.append(masked)
    for masked in recall[:MAX_RECALL]:
        q = f'Which {lib} API is described here? "{masked}"\nReply with only the API name.'
        out.append(("recall", SYSTEM, q, name))
    return [(t, [{"role": "system", "content": sys}, {"role": "user", "content": u},
                 {"role": "assistant", "content": a}]) for t, sys, u, a in out]


def main():
    exam = [json.loads(line) for line in open(OUT / "exam.jsonl", encoding="utf-8")]
    exam_words = [words(q["source_sentence"]) for q in exam]
    exam_urls = {q["url"] for q in exam}
    pages = []
    for crawl, source in [("react_docs", "react"), ("mdn_js", "mdn")]:
        for line in open(ROOT / "datasets" / "crawl_index" / f"{crawl}.jsonl", encoding="utf-8"):
            entry = json.loads(line)
            path = ROOT / "datasets" / "raw" / crawl / entry["html_file"]
            if not path.exists():
                continue
            soup = BeautifulSoup(read_html(path), "lxml")
            info = api_info(source, entry["url"], soup)
            if info and info["name"] not in {p[1]["name"] for p in pages}:
                pages.append((entry["url"], info, *page_parts(soup)))
    forbidden = {q["source_sentence"] for q in exam} | {p[1]["intro"] for p in pages if p[1]["intro"]}
    rows, counts = {"train": [], "valid": []}, Counter()
    for url, info, prose, code in pages:
        held_out = int(hashlib.md5(url.encode()).hexdigest(), 16) % 100 < 5
        split = "valid" if held_out and url not in exam_urls else "train"  # exam APIs always trainable
        for kind, messages in pairs_for_page(info, prose, code, forbidden, exam_words):
            if sum(len(m["content"]) for m in messages) / 3.2 > MAX_TOKENS:
                continue
            rows[split].append({"messages": messages})
            counts[(info["era"], kind)] += 1
    rng = random.Random(0)
    for split, cap in [("train", int(MAX_PAIRS * 0.95)), ("valid", int(MAX_PAIRS * 0.05))]:
        rng.shuffle(rows[split])
        rows[split] = rows[split][:cap]
    (OUT / "sft").mkdir(exist_ok=True)
    for split, data in rows.items():
        with open(OUT / "sft" / f"{split}.jsonl", "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in data)
    leaks = sum(q["source_sentence"] in m["content"] for data in rows.values() for r in data
                for m in r["messages"] for q in exam)
    print(f"API pages: {len(pages)}  train: {len(rows['train'])}  valid: {len(rows['valid'])}")
    print("pairs by (era, type) before cap:", dict(sorted(counts.items())))
    print(f"leak check: {leaks} rows contain an exam source sentence")


if __name__ == "__main__":
    main()
