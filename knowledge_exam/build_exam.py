"""
Build the knowledge exam and the retrieval corpus from the crawled docs.

Reads datasets/raw/{react_docs,mdn_js}/ and writes:
  knowledge_exam/exam.jsonl    one masked "which API is this?" question per line
  knowledge_exam/corpus.jsonl  one {url, text} line per crawled page (for retrieve.py)

Run with the crawler venv (needs bs4 + lxml):
    .venv/bin/python knowledge_exam/build_exam.py
"""

import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent
CRAWLS = ["react_docs", "mdn_js"]
PER_ERA = 55            # questions per era (new / old), React first, JS fills the rest
MAX_REACT_PER_ERA = 25
MAX_PER_JS_GROUP = 6    # e.g. at most 6 Temporal.* questions, so one object can't dominate

# React APIs added in React 19 / 19.1 / 19.2 (react.dev blog posts) or later.
REACT_NEW = {
    "use", "useActionState", "useOptimistic", "useFormStatus", "useEffectEvent", "Activity",
    "ViewTransition", "addTransitionType", "cache", "cacheSignal", "captureOwnerStack",
    "requestFormReset", "preconnect", "prefetchDNS", "preinit", "preinitModule", "preload",
    "preloadModule", "prerender", "prerenderToNodeStream", "resume", "resumeToPipeableStream",
    "resumeAndPrerender", "resumeAndPrerenderToNodeStream",
}
# React APIs that existed before React 19 (React 16.8-18 era).
REACT_OLD = {
    "useState", "useEffect", "useLayoutEffect", "useInsertionEffect", "useMemo", "useCallback",
    "useRef", "useContext", "useReducer", "useId", "useTransition", "useDeferredValue",
    "useSyncExternalStore", "useImperativeHandle", "useDebugValue", "Fragment", "Profiler",
    "StrictMode", "Suspense", "act", "createContext", "lazy", "memo", "startTransition",
    "Children", "cloneElement", "Component", "createElement", "createRef", "forwardRef",
    "isValidElement", "PureComponent", "createPortal", "flushSync", "createRoot", "hydrateRoot",
    "renderToPipeableStream", "renderToReadableStream", "renderToStaticMarkup", "renderToString",
}
# Fallback for MDN pages without a Baseline badge (2023+ JavaScript features).
JS_NEW_FALLBACK = re.compile(
    r"^(Object\.groupBy|Map\.groupBy|Promise\.withResolvers|Promise\.try|Array\.fromAsync|"
    r"Set\.prototype\.(union|intersection|difference|symmetricDifference|isSubsetOf|isSupersetOf|isDisjointFrom)|"
    r"Iterator(\.from|\.prototype\.\w+)|RegExp\.escape|Float16Array|Math\.f16round|Error\.isError|"
    r"Math\.sumPrecise|Uint8Array\.(fromBase64|fromHex|prototype\.\w+)|"
    r"Array\.prototype\.(toSorted|toReversed|toSpliced|with|findLast|findLastIndex)|"
    r"String\.prototype\.(isWellFormed|toWellFormed)|ArrayBuffer\.prototype\.(transfer\w*|resize)|Temporal.*)$"
)
IDENT = re.compile(r"^[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)*$")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z<`])")


def clean(text):
    """Collapse whitespace and undo the stray spaces get_text(" ") leaves before punctuation."""
    text = re.sub(r"\s+([.,;:!?)])", r"\1", " ".join(text.split()))
    return re.sub(r"(?<!\.)\.\.(?!\.)", ".", text)


def read_html(path):
    """Read a raw page, undoing Latin-1 mojibake (same trick as scripts/run_pipeline.py)."""
    html = path.read_text(encoding="utf-8")
    try:
        return html.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return html


def main_text(soup):
    """Visible text of the page's main article, whitespace-collapsed."""
    root = soup.find("article") or soup.find("main") or soup.body or soup
    for tag in root.find_all(["script", "style", "svg", "nav", "button"]):
        tag.decompose()
    for tag in root.select("details.baseline-indicator"):
        tag.decompose()
    return clean(root.get_text(" "))


def first_sentence(p):
    return SENTENCE_END.split(clean(p.get_text(" ")))[0]


def mdn_era(soup, name):
    """'new' / 'old' from MDN's Baseline badge, the hand list, or None to skip the page."""
    badge = soup.select_one(".baseline-indicator")
    if badge is None:
        return ("new", "hand list") if JS_NEW_FALLBACK.match(name) else (None, "no badge")
    kind = [c for c in badge.get("class", []) if c != "baseline-indicator"]
    text = clean(badge.get_text(" "))
    if "discouraged" in kind:
        return None, "deprecated"
    if "low" in kind or "not" in kind or "Limited availability" in text:
        return "new", text[:40]
    years = [int(y) for y in re.findall(r"\b(?:since|Baseline) (?:\w+ )?(20\d\d)\b", text)]
    return ("new" if years and min(years) >= 2023 else "old"), text[:40]


def mask(sentence, names):
    """Blank out the API name (exactly once); None if it still leaks or appears twice."""
    for n in sorted(names, key=len, reverse=True):
        sentence = re.sub(r"(?<![\w$.])" + re.escape(n) + r"(?![\w$])", "___", sentence)
    short = sorted(names, key=len)[0]
    if sentence.count("___") != 1 or re.search(r"(?<![\w$])" + re.escape(short) + r"(?![\w$])", sentence):
        return None
    return sentence


def api_info(source, url, soup):
    """Name, era, name spellings and intro sentence of a single-API doc page, else None."""
    h1 = soup.find("h1")
    if h1 is None:
        return None
    if source == "react":
        if not re.search(r"/reference/react(-dom)?/", url) or "/components/" in url:
            return None
        name = clean(h1.get_text(" ")).split(" ")[0].strip("<>")
        era = "new" if name in REACT_NEW else "old" if name in REACT_OLD else None
        intro = next((p for p in h1.find_all_next("p", limit=8)
                      if "text-xl" in (p.parent.get("class") or [])), None)
        names, why = {name, f"<{name}>"}, "hand list (REACT_NEW / REACT_OLD)"
    else:
        if "/Global_Objects/" not in url:
            return None
        name = clean(h1.get_text(" ")).removesuffix("()")
        if not IDENT.match(name) or name.startswith("handler."):  # skip Proxy traps
            return None
        era, why = mdn_era(soup, name)
        intro = next((p for p in h1.find_all_next("p", limit=6)
                      if not p.find_parent(["details", "aside"])
                      and not p.find_parent(class_=re.compile("notecard"))), None)
        last = name.split(".")[-1]
        names = {name, name + "()", last, last + "()"}
    if era is None:
        return None
    return {"source": source, "lib": "React" if source == "react" else "JavaScript", "name": name,
            "era": era, "why": why, "names": names, "intro": first_sentence(intro) if intro else None}


def question_from_page(source, url, soup):
    """Make one question dict from a doc page, or return None if the page doesn't fit."""
    info = api_info(source, url, soup)
    if info is None or info["intro"] is None:
        return None
    sentence = info["intro"]
    masked = mask(sentence, info["names"])
    if masked is None or len(masked.split()) < 6:
        return None
    return {"source": source, "era": info["era"], "era_evidence": info["why"], "answer": info["name"],
            "url": url, "source_sentence": sentence,
            "question": f'Which {info["lib"]} API is described here? "{masked}"'}


def balanced(questions, seed=0):
    """Pick about PER_ERA questions per era: all React (capped), then JS spread across objects."""
    rng = random.Random(seed)
    picked = []
    for era in ("new", "old"):
        react = [q for q in questions if q["source"] == "react" and q["era"] == era]
        rng.shuffle(react)
        react = react[:MAX_REACT_PER_ERA]
        groups = defaultdict(list)
        for q in questions:
            if q["source"] == "mdn" and q["era"] == era:
                groups[q["answer"].split(".")[0]].append(q)
        js = []
        for key in sorted(groups):
            rng.shuffle(groups[key])
            js.extend(groups[key][:MAX_PER_JS_GROUP])
        rng.shuffle(js)
        picked += react + js[:PER_ERA - len(react)]
    rng.shuffle(picked)  # mixed order, so --limit N gives a mix of eras and sources
    return picked


def main():
    questions, seen = [], set()
    with open(OUT / "corpus.jsonl", "w", encoding="utf-8") as corpus:
        for crawl in CRAWLS:
            source = "react" if crawl == "react_docs" else "mdn"
            index = ROOT / "datasets" / "crawl_index" / f"{crawl}.jsonl"
            for line in index.read_text(encoding="utf-8").splitlines():
                entry = json.loads(line)
                path = ROOT / "datasets" / "raw" / crawl / entry["html_file"]
                if not path.exists() or entry["url"] in seen:
                    continue
                seen.add(entry["url"])
                soup = BeautifulSoup(read_html(path), "lxml")
                q = question_from_page(source, entry["url"], soup)
                if q and q["answer"] not in {x["answer"] for x in questions}:
                    questions.append(q)
                corpus.write(json.dumps({"url": entry["url"], "text": main_text(soup)}) + "\n")
    exam = balanced(questions)
    with open(OUT / "exam.jsonl", "w", encoding="utf-8") as f:
        for i, q in enumerate(exam, 1):
            f.write(json.dumps({"id": i, **q}) + "\n")
    print(f"pages in corpus: {len(seen)}  candidate questions: {len(questions)}")
    print("candidates:", dict(Counter((q["source"], q["era"]) for q in questions)))
    print("exam:      ", dict(Counter((q["source"], q["era"]) for q in exam)))


if __name__ == "__main__":
    main()
