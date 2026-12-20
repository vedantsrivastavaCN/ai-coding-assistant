# Knowledge exam: does a small model know new JavaScript and React APIs?

## The question

Small models are trained on data up to a cut-off date. React 19 (Dec 2024), 19.1, 19.2 (Oct 2025)
and the JavaScript features that reached browsers in 2023–2026 (`Object.groupBy`, Set methods,
iterator helpers, `Float16Array`, `Temporal` …) may be missing or rare in that data.

This experiment measures three things:

1. Does the model know **old** APIs (`useState`, `Array`, `encodeURI` …)?
2. Does it know **new** APIs (`useOptimistic`, `<Activity>`, `Intl.DurationFormat` …)?
3. Does giving it the matching documentation (**RAG**, retrieval-augmented generation) close the gap?

## Results (run on 2026-12-20, M2 Pro 16 GB)

110 questions: 55 about APIs added recently (React 19 / 19.2, JavaScript features that became Baseline in 2023 or later) and 55 about older ones. Greedy decoding, exact-name scoring.

| Model | New APIs | Old APIs |
|---|---|---|
| Qwen3-1.7B, closed-book | **2%** (1/55) | 25% (14/55) |
| Qwen3-1.7B + docs search (RAG) | 53% (29/55) | 58% (32/55) |
| Qwen3-1.7B **fine-tuned on the docs**, closed-book | **35%** (19/55) | 47% (26/55) |
| Qwen3-1.7B **fine-tuned on the docs + RAG** | **76%** (42/55) | **84%** (46/55) |
| Qwen3-4B, closed-book | 7% (4/55) | 45% (25/55) |
| Qwen3-4B + RAG | 69% (38/55) | 65% (36/55) |
| Qwen2.5-Coder-1.5B, closed-book | 5% (3/55) | 53% (29/55) |
| Qwen2.5-Coder-1.5B + RAG | 55% (30/55) | 60% (33/55) |

What this shows:

1. **The models don't know the new APIs.** Every model scores 2-7% on new APIs closed-book versus 25-53% on old ones. Their training data ends before React 19 and ES2023+ became common.
2. **Looking up the docs closes most of the gap.** RAG lifts the 1.7B model from 2% to 53% on new APIs, without any training.
3. **Fine-tuning on the docs does teach new APIs, but less well than looking them up** (2% to 35% closed-book). The fine-tuned model never saw the exam sentences (checked by script), so this is real learning from other sentences on the same pages.
4. **Both together are best:** the fine-tuned 1.7B model with RAG (76% / 84%) beats the 2.4x bigger Qwen3-4B with RAG (69% / 65%).
5. The remaining mistakes are real confusions between near-identical APIs (`preloadModule` vs `preinitModule`, `toLocaleString` vs `toLocaleDateString`), not formatting problems: no wrong reply was longer than four words.

Caveats: 55 questions per group is small (one question = 1.8 points), the search finds the exact source page only 35% of the time (the answer name is in the retrieved text 93% of the time), and "old" JavaScript questions are often obscure methods (`Atomics.and`), so "old" doesn't mean "famous".

## How the questions are made (`build_exam.py`)

Every question comes from one crawled doc page (react.dev or MDN):

- Take the page's one-sentence description, e.g. MDN:
  *"The Float16Array typed array represents an array of 16-bit floating point numbers …"*
- Hide the API name: *"The ___ typed array represents an array of 16-bit floating point numbers …"*
- Ask: *Which JavaScript API is described here?* The answer is the name (`Float16Array`).

A page is skipped when it is not a single API (operators, overview pages, HTML elements like
`<form>`, Proxy traps), when the name still shows up after masking (it would give the answer
away), or when the name appears twice in the sentence (the blanked sentence says too little).

Each question is tagged **new** or **old**:

- **MDN (JavaScript):** from the page's *Baseline* badge. "Newly available", "Limited availability",
  or available in browsers since 2023 or later → new. Earlier → old. Deprecated pages are skipped.
  (So `findLast`, Baseline since 2022, counts as old, while `toSorted`, since 2023, counts as new.)
  Pages with no badge use a short hand-written list of 2023+ features, otherwise they are skipped.
- **React:** a hand-written list (`REACT_NEW` / `REACT_OLD` in `build_exam.py`) based on the
  React 19 and 19.2 release posts on react.dev. Experimental APIs are skipped.

The exam is balanced to roughly 55 new and 55 old questions. React questions come first (there are
only about 25 new React APIs); JavaScript questions fill the rest, at most 6 per top-level object so
`Temporal.*` can't dominate. `build_exam.py` prints the exact counts.

## Closed-book vs RAG (`retrieve.py`, `run_exam.py`)

- **closed** — the model sees only the question.
- **rag** — we first search the crawled docs with BM25 (a classic keyword-ranking formula, no neural
  network) and paste the top 3 chunks (~250 words each) above the question.

**Why the source sentence is removed from the search index:** the question *is* that sentence with
the name blanked out. If it stayed in the index, search would find it word for word, and the model
would just copy the name sitting next to it — that tests copy-paste, not knowledge lookup. So, for
each question, that one sentence is deleted from every page before searching. The rest of the page
(examples, parameter tables, the title) stays, which is what a real lookup would have.

Each answer is scored with a forgiving exact match: backticks, `()`, `<>`, `React.` and
`.prototype.` are ignored, case is ignored, and the name may appear anywhere in the first 6 words
of the first line of the reply. Anything else counts as wrong.

## How to run

First crawl `react_docs` and `mdn_js`: see "Get the docs data" in the [main README](../README.md).

```bash
# 1. Build the exam + corpus (crawler venv; re-run after any new crawl)
.venv/bin/python knowledge_exam/build_exam.py

# 2. Try the search on its own
.venv-mlx/bin/python knowledge_exam/retrieve.py "lets you optimistically update the UI"

# 3. Quick check (10 questions)
.venv-mlx/bin/python knowledge_exam/run_exam.py --model mlx-community/Qwen3-1.7B-4bit --mode closed --limit 10
```

Options: `--model <hf id>`, `--adapter <LoRA folder>` (for a fine-tuned model), `--mode closed|rag`,
`--limit N`, `--max-tokens` (default 40). Decoding is greedy, so runs are repeatable.
Qwen3's "thinking" mode is switched off.

## How to read the results

- `results/<model>[_<adapter>]_<mode>.jsonl` — one line per question: the reply, whether it was
  correct, the 3 retrieved URLs, and two retrieval checks.
- `results/summary.md` (and `summary.json`) — one row per run, rebuilt after every run:
  - **new APIs / old APIs** — accuracy per era, with counts. Then the same split by React vs JS.
  - **source page in top-3** — how often search found the page the question came from.
  - **answer name in top-3** — how often the answer's name appears anywhere in the retrieved text.
    If RAG fails while this is high, the model had the answer in front of it and still missed it.
    (For short or common names like `Math` this check is loose.)
- Rows ending in `_limitN` are partial smoke tests.

What to look for: if **closed-book new** is much lower than **closed-book old**, the model's
training data is missing the new APIs. If **RAG new** rises close to **RAG old**, looking up the
docs fixes most of the gap. With about 50 questions per era, differences under ~10 points are
within noise — report them as "about the same".

Limits worth saying out loud: the era list for React is hand-made; MDN coverage depends on what the
crawler reached (it stops at its page cap); and naming an API from one sentence is harder than
using it in code, so this measures recall of names, not coding skill.

## Full-run commands

Run these when the machine is otherwise idle (each takes a few minutes on an M-series Mac):

```bash
cd ~/Developer/WEB\ DEV/DUMPS/ai-coding-assistant
.venv/bin/python knowledge_exam/build_exam.py
for m in mlx-community/Qwen3-1.7B-4bit mlx-community/Qwen3-4B-4bit mlx-community/Qwen2.5-Coder-1.5B-Instruct-4bit; do
  for mode in closed rag; do
    .venv-mlx/bin/python knowledge_exam/run_exam.py --model $m --mode $mode
  done
done
cat knowledge_exam/results/summary.md
```

For a fine-tuned LoRA adapter, add `--adapter <path to adapter folder>` and run both modes again.

## Part 2: can fine-tuning on the docs teach the new APIs?

RAG gives the model the docs at question time. The other option is to train the docs into the
model's weights with LoRA (a small add-on to the model, trained while the model itself stays frozen).
`build_docs_sft.py` turns every single-API page (881 pages, new and old) into short chat pairs:

| type | prompt | answer |
|---|---|---|
| explain | Explain the React API `useOptimistic`. | ~120–200 words: description, syntax, parameters, return value |
| signature | What are the parameters and return value of … `X`? | syntax block, parameters, return value |
| example | Show a short example that uses … `X`. | the page's first short code example |
| recall | Which React API is described here? "Call ___ at the top level of …" | `useOptimistic` |

Recall pairs use the same masking code and the same prompt as the exam, but **other** sentences
from the page.

**No-leak rule.** The training data must not contain the answers to the exam in the exam's own words,
or we would be testing memorisation of the test. So:

- the intro sentence of **every** API page (the sentence an exam question is made from) is never used,
  whether or not that page is in the current exam;
- any sentence whose words overlap 80% or more with an exam sentence is dropped too (this catches
  near-copies like `Array.prototype.toSorted` vs `TypedArray.prototype.toSorted`);
- the script checks at the end that no exam source sentence appears in any row (`leak check: 0`).

Everything else on the page (usage notes, parameters, examples) is allowed. It is fair game, the
same way a student may study the docs but not the exam paper. Pages are split 95/5 into train/valid
by a hash of the URL. Exam pages always stay in train, so every exam API is studied.
If you rebuild the exam, rebuild this data too.

```bash
.venv/bin/python knowledge_exam/build_exam.py          # exam first
.venv/bin/python knowledge_exam/build_docs_sft.py      # then the training data
.venv-mlx/bin/python -m mlx_lm lora --config knowledge_exam/lora_docs_qwen3_1.7b.yaml
for mode in closed rag; do
  .venv-mlx/bin/python knowledge_exam/run_exam.py --model mlx-community/Qwen3-1.7B-4bit \
    --adapter knowledge_exam/adapters/docs-1.7b --mode $mode
done
```

Compare the `Qwen3-1.7B-4bit_docs-1.7b_closed` row with `Qwen3-1.7B-4bit_closed`. If new-API
accuracy rises, the fine-tune taught the names. Also check that old-API accuracy did not drop.
