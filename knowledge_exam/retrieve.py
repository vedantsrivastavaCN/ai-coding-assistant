"""
Small BM25 search over the crawled React + MDN docs (knowledge_exam/corpus.jsonl).

Pages are cut into ~250-word chunks. search(query, remove=sentence) first deletes
`sentence` from every page that contains it, so the exam question's own source
sentence can never be the thing that matches.

Try it:
    .venv-mlx/bin/python knowledge_exam/retrieve.py "groups the elements of a given iterable"
"""

import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

CORPUS = Path(__file__).resolve().parent / "corpus.jsonl"
CHUNK_WORDS = 250
K1, B = 1.5, 0.75
STOP = set("a an and are as at be by for from in is it of on or that the this to with you your".split())


def tokens(text):
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP]


def chunk(text):
    words = text.split()
    return [" ".join(words[i:i + CHUNK_WORDS]) for i in range(0, len(words), CHUNK_WORDS)]


def load_index(path=CORPUS):
    """Read the corpus and build an inverted BM25 index over its chunks."""
    pages = [json.loads(line) for line in open(path, encoding="utf-8")]
    chunks, postings, df = [], defaultdict(list), Counter()
    for page_id, page in enumerate(pages):
        for text in chunk(page["text"]):
            tf = Counter(tokens(text))
            cid = len(chunks)
            chunks.append({"page": page_id, "url": page["url"], "text": text, "len": sum(tf.values())})
            for term, n in tf.items():
                postings[term].append((cid, n))
            df.update(tf.keys())
    avgdl = sum(c["len"] for c in chunks) / max(len(chunks), 1)
    return {"pages": pages, "chunks": chunks, "postings": postings, "df": df, "avgdl": avgdl}


def bm25(index, term, tf, length):
    n = len(index["chunks"])
    idf = math.log(1 + (n - index["df"][term] + 0.5) / (index["df"][term] + 0.5))
    return idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / index["avgdl"]))


def search(index, query, k=3, remove=None):
    """Top-k chunks for `query` as [{url, text, score}], with `remove` cut out of the docs."""
    q = set(tokens(query))
    hidden = {i for i, p in enumerate(index["pages"]) if remove and remove in p["text"]}
    scores = defaultdict(float)
    for term in q:
        for cid, tf in index["postings"].get(term, []):
            c = index["chunks"][cid]
            if c["page"] not in hidden:
                scores[cid] += bm25(index, term, tf, c["len"])
    results = [{"url": index["chunks"][cid]["url"], "text": index["chunks"][cid]["text"], "score": s}
               for cid, s in scores.items()]
    for page_id in hidden:  # re-chunk pages that held the sentence, now without it
        page = index["pages"][page_id]
        for text in chunk(page["text"].replace(remove, " ")):
            tf = Counter(tokens(text))
            s = sum(bm25(index, t, tf[t], sum(tf.values())) for t in q if tf[t])
            results.append({"url": page["url"], "text": text, "score": s})
    return sorted(results, key=lambda r: r["score"], reverse=True)[:k]


if __name__ == "__main__":
    idx = load_index()
    print(f"{len(idx['pages'])} pages, {len(idx['chunks'])} chunks")
    for r in search(idx, " ".join(sys.argv[1:]) or "groups elements of an iterable"):
        print(f"{r['score']:.2f}  {r['url']}\n      {r['text'][:160]}...")
