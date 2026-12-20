# Page Doctor: a small local model that explains why a web page is slow

Lighthouse (the tool behind PageSpeed Insights) tells you *what* it measured:
dozens of checks, numbers and warnings. Page Doctor reads that report and
answers the question people actually have: **what is making this page slow or
hard to use, what matters most, and how do I fix it?** It runs on a laptop with
a 1.7B-parameter model, so no page data goes to a cloud AI.

```text
$ python pagedoctor/doctor.py https://example.com

## Verdict
Performance 75/100 on mobile (needs work). Accessibility 94/100.
Biggest problem: images are much bigger than they need to be [heavy-image].

## Performance problems (biggest impact first)
1. **Images are much bigger than they need to be** [heavy-image]
   Evidence: LCP 26.0 s (good is under 2.5 s); Lighthouse: "Improve image delivery" (Est savings of 4,843 KiB).
   - /assets/hero-1-full.jpg — 4,887 KiB
   Fix: Resize images to the size they are shown at, serve WebP or AVIF, and use `srcset`/`sizes` ...
   Learn more: https://developer.chrome.com/docs/performance/insights/image-delivery
...
```

## How it works

```
web page ──► Lighthouse (mobile) ──► evidence sheet ──► fine-tuned Qwen3-1.7B ──► diagnosis
              run_lighthouse.py       build_dataset.py      (LoRA, MLX)              doctor.py
```

1. **Test pages with known problems** (`make_pages.py`). 600 realistic pages
   (blog, shop, landing, docs …). On each one we add a random mix of real
   mistakes: a 5 MB hero image, `loading="lazy"` on the main image,
   render-blocking CSS/JS, long JavaScript tasks, images without sizes, a banner
   that pushes content down, unused JavaScript, a huge DOM, a slow server, and
   accessibility mistakes (missing alt text, unlabeled fields, low contrast,
   skipped headings, disabled zoom …). About 1 page in 12 is left clean, so the
   model also learns to say "this page is fine".
   Because we add the problems ourselves, **we know the right answer for every page.**
2. **Lighthouse** (`run_lighthouse.py`, served by `serve_site.py`, a server that
   gzips and caches properly so only our mistakes get flagged).
3. **Evidence sheet** (`build_dataset.py`): the 300 KB Lighthouse report is cut
   down to ~25 lines: scores, Core Web Vitals, the LCP element, page size and
   every flagged check with the offending file or HTML and its learn-more link.
4. **Reference diagnosis** (`build_dataset.py`): written by rules from the
   evidence only, so it never contains a number or link that isn't in the input.
   Problems are ranked by estimated impact and tagged, e.g. `[render-blocking]`.
5. **Fine-tune** Qwen3-1.7B with LoRA on a 16 GB Mac (`lora_qwen3_1.7b.yaml`).
6. **Evaluate** (`evaluate.py`) on held-out pages and on real websites the model
   never saw.

## Why fine-tune instead of just prompting?

Fine-tuning is good at teaching a *behaviour* and bad at teaching new *facts*.
Here the facts are all in the evidence sheet; what the model must learn is the
behaviour: read 25 lines of measurements, connect them to causes (TBT 3,000 ms
means long JavaScript tasks; CLS with an unsized-image culprit means missing
width/height), rank by impact, never invent a number, and answer in a fixed,
machine-checkable format. The evaluation compares the fine-tuned 1.7B model with
the same model given a long, detailed prompt, and with a bigger 4B model.

## How answers are scored (automatically, no human judging)

| Check | Meaning |
|---|---|
| Problem F1 (strict) | Did it name the right problems with the right tags? |
| Problem F1 (lenient) | Same, but also credits plain-English mentions ("render-blocking", "TBT"), which is fairer to models that weren't trained on our tags |
| Top-1 accuracy | Did it pick the right *biggest* problem? |
| Invented numbers / links / file paths | Every number with a unit, every URL and every file path in the answer must appear in the evidence |
| Format | Does the answer follow the expected sections? |

## Results

Measured on 2026-12-20 on an M2 Pro (16 GB). "Tuned" is Qwen3-1.7B (4-bit) with a LoRA adapter
(about 1 hour of training on the laptop). The untuned models get the long, detailed prompt
(`--prompt full`) that spells out the format and every tag. **All rows are scored against the
current (v4) answer key**, so older versions lose a little for not knowing the newer labels.

**Real websites (58 popular sites, never used for training):**

| Model | Problems F1 (strict) | Lenient F1 | Precision | Found (recall) | Accessibility F1 | Biggest problem right | Invented links / file paths | Time per page |
|---|---|---|---|---|---|---|---|---|
| **Qwen3-1.7B tuned v4** | 83.3% | 84.3% | 92.0% | 76.1% | 93.3% | 43.1% | 1.6% / 1.6% | 11 s |
| Qwen3-1.7B tuned v3 | 81.8% | 83.3% | 92.7% | 73.1% | 89.3% | 43.1% | 0.6% / 3.9% | 11 s |
| Qwen3-1.7B tuned v2 | 79.4% | 84.5% | 95.2% | 68.0% | 79.7% | 27.6% | 0.8% / 0.0% | 11 s |
| Qwen3-1.7B tuned v1 | 66.5% | 83.7% | 95.6% | 51.0% | 33.9% | 27.6% | 2.0% / 0.0% | 49 s |
| Qwen3-1.7B untuned | 0.4% | 61.3% | 33.3% | 0.2% | 4.5% | 0.0% | 3.7% / 0.0% | 14 s |
| Qwen3-4B untuned | 11.5% | 38.5% | 80.6% | 6.2% | 76.0% | 10.3% | 8.9% / 0.0% | 11 s |

**Synthetic test pages** (held out; v1's row covers its 70 pages, v2 138, v3/v4 172):

| Model | Problems F1 (strict) | Lenient F1 | Precision | Found (recall) | Accessibility F1 | Biggest problem right | Invented links / file paths | Time per page |
|---|---|---|---|---|---|---|---|---|
| **Qwen3-1.7B tuned v4** | 95.8% | 90.5% | 97.5% | 94.2% | 100.0% | 97.7% | 0.0% / 0.0% | 3 s |
| Qwen3-1.7B tuned v3 | 93.3% | 94.2% | 98.9% | 88.3% | 100.0% | 95.3% | 0.2% / 0.0% | 3 s |
| Qwen3-1.7B tuned v2 | 92.7% | 93.0% | 99.7% | 86.7% | 100.0% | 97.1% | 0.0% / 0.0% | 3 s |
| Qwen3-1.7B tuned v1 | 90.0% | 90.7% | 99.2% | 82.3% | 100.0% | 95.7% | 0.0% / 1.8% | 2 s |
| Qwen3-1.7B untuned | 1.2% | 57.2% | 10.0% | 0.6% | 5.2% | 4.3% | 16.5% / 0.0% | 3 s |
| Qwen3-4B untuned | 16.9% | 46.0% | 78.9% | 9.5% | 58.3% | 25.7% | 11.9% / 0.0% | 5 s |

What the numbers say:

- After about an hour of training on a laptop, the 1.7B model reads Lighthouse evidence far better
  than the same model with a careful prompt, and better than a model 2.4x its size.
- The untuned models **invent documentation links** (e.g. `developer.chrome.com/docs/lighthouse/performance/slow-server/`,
  which doesn't exist); the tuned model almost only cites what the evidence shows.
- When the untuned 4B model is handed the full list of accessibility rule ids, it names them well;
  where it fails is performance: it finds 6% of the problems.
- The weakest skill is ranking: the tuned model picks the single biggest problem on 43% of real sites,
  mostly confusing two close costs (e.g. render-blocking files vs long JavaScript tasks).

## Does following the advice actually make pages faster?

Naming the right problems is not the same as helping. So we applied the model's fixes and measured
again: 3 Lighthouse runs before and 3 after, medians compared.

**Synthetic pages** (`before_after.py`, 20 held-out pages, fixes applied exactly as the model named
them; problems it missed stay broken): median score 84 → **100** with v4, better on 10 of 20 pages,
worse on 0 (v3: 84 → 100, better on 7). Swapping the 5 MB hero image for the right-sized WebP took
LCP from about 25 s to 0.8 s.

**Real websites** (`real_before_after.py`). We can't edit other people's sites, so each site is
*recorded* once through a local proxy (mitmproxy saves every file from every domain) and *replayed*:
3 runs as recorded, then 3 runs with the model's fixes applied to the exact files it named
(`replay_fixes.py`): images re-encoded to WebP at about the displayed size, `defer` on named scripts,
critical CSS inlined with [beasties](https://github.com/danielroe/beasties) for named stylesheets,
the LCP image's `loading`/`fetchpriority`, image `width`/`height`. Server and JavaScript-code problems
can't be fixed this way and are not attempted.

| Site | v3 fixes applied | v3 score | v4 fixes applied | v4 score |
|---|---|---|---|---|
| wordpress.org | heavy-image, lazy-lcp, render-blocking | 71 → 68 | heavy-image, render-blocking | 71 → 72 |
| nasa.gov | heavy-image, render-blocking | 67 → 67 | heavy-image, render-blocking | 67 → 66 |
| python.org | heavy-image, render-blocking | 86 → 88 | heavy-image, render-blocking | 86 → 85 |
| npmjs.com | render-blocking | 73 → 79 | heavy-image, render-blocking | 73 → 98 |
| stripe.com | heavy-image, render-blocking | 74 → 68 | render-blocking | 74 → 74 |
| bbc.com | none | 65 → 62 | none applicable | 65 → 62 |
| theguardian.com | unsized-images | 88 → 86 | none applicable | 88 → 88 |
| dev.to | render-blocking | 72 → 71 | heavy-image | 72 → 73 |
| apple.com | render-blocking | 72 → 85 | heavy-image, render-blocking | 72 → 76 |
| allrecipes.com | render-blocking | 71 → 87 | render-blocking | 71 → 87 |
| go.dev | lazy-lcp, render-blocking, unsized-images | 99 → 98 | render-blocking, unsized-images | 99 → 94 |

| | v3 | v4 |
|---|---|---|
| Median score before → after | 72 → 79 | 72 → 76 |
| Average change | +1.9 | +3.4 |
| Sites clearly better (> +5) | 3 | 2 |
| Sites clearly worse (< −5) | 1 | 0 |

How to read it:

- **Run-to-run noise is about ±3 points even on a replay.** python.org got identical fixes from v3
  and v4 and scored 88 vs 85; BBC, with nothing changed, scored 62, 72 and 51 in three runs.
- **The biggest wins come from the simplest fixes on the right files:** `defer` on two named scripts
  took allrecipes.com from 71 to 87 (TBT 590 → 46 ms); v4 fixing both render-blocking files and the
  hero image on npmjs.com took it from 73 to 98 (LCP 6.4 → 2.4 s).
- **v4 never made a site clearly worse.** v3 hurt stripe.com (74 → 68) by also shrinking images that
  Lighthouse estimated save 0 ms; v4 lists those as low impact and skips them.
- **v4 lost a win on apple.com** (v3: 72 → 85, v4: 72 → 76): it named only one of the two blocking
  scripts correctly; for the other it blended two real paths into one that doesn't exist. That is why
  the scorer now also counts **invented file paths**.
- A first attempt that loaded CSS later *without* inlining the critical part made pages worse
  (dev.to CLS 0 → 1): the page painted unstyled, then jumped. The real fix needs both halves.

### How each version fixed the last one's mistakes

**v1 → v2: answers ran out of room and met unfamiliar rules.** On real sites v1 found only half the
problems. 48 of 58 answers hit the 1,000-token limit (real sites have 10+ problems each), and half the
accessibility problems on real sites were rules the test pages never contained. v2 explains at most 5
problems per section and lists the rest on one "Also flagged" line, and adds 600 pages with 3 new
performance problems (short cache lifetimes, redirects, legacy JavaScript) and 8 new accessibility rules
(missing `<main>`, empty headings, unlabelled `<select>`, untitled iframes, invalid ARIA roles and
others). Answers at the length limit fell to 19 of 58, and accessibility F1 rose from 34% to 80%.

**v2 → v3: the model ranked any large DOM first.** In 17 of v2's real-site misses it put "large DOM"
first, e.g. a 2,493-element page ranked above problems costing seconds. Every synthetic "huge DOM"
page had about 11,240 elements, so the model never saw a *moderately* large DOM. v3 adds 400 pages
whose DOM size varies from about 1,500 to 11,000 elements (`make_pages.py --version 3`). Large-DOM-first
mistakes fell from 17 to 3. Retrained from scratch: 1,277 pages, 260 steps, about 70 minutes.

**The answer key had a mistake too.** While checking v3's ranking misses, the reference rule turned
out to blame oversized images for the page's *whole* LCP gap whenever Lighthouse flagged images,
even when Lighthouse itself estimated that fixing them saves 0 ms (one site: 9 KiB of image savings
and 2.2 s of blocked main thread, keyed as "images are the biggest problem"). The rule now uses
Lighthouse's own estimate of the LCP the images cost. On synthetic pages the two numbers agree
(a 4.8 MB hero image costs ~24 s either way), so **no training or synthetic-test label changed**; only
34 of the 58 real-site "biggest problem" keys did. All saved answers were re-scored against the
corrected key (`evaluate.py --rescore`). This is why v1's earlier "62% biggest problem right" became
27.6%: v1 had learned "images first", which matched the faulty key.

**v3 → v4: the model didn't know how much each fix would save.** The real-site before/after test
showed that v3 recommended shrinking images that Lighthouse itself estimated save 0 ms. The evidence
sheet showed savings in KiB but not Lighthouse's estimate in milliseconds. v4's evidence sheet adds
`[est. time saved: LCP 950 ms]` (or `none measurable`) to every flagged check. Problems with no
measurable saving go on one "Low impact" line instead of being explained as if they mattered. The
"lazy-loaded LCP image" label is split into Lighthouse's three real checks (lazy-loaded, no
`fetchpriority="high"`, not in the HTML), each with its own fix. Same pages, same training settings.
Result: F1 and accessibility F1 up, invented file paths down (3.9% → 1.6%), no site made clearly
worse. It lost one big win (apple.com) to a blended file path.

## Run it yourself

```bash
# 0. one-time setup (Node 22+, Chrome installed). First crawl mdn_webdev: see "Get the docs data" in the main README
cd pagedoctor && npm install && cd ..
python3 -m venv .venv-mitm && .venv-mitm/bin/pip install mitmproxy==12.3.2 pillow==13.0.0   # only for the real-site before/after test
python3 -m venv .venv-mlx && .venv-mlx/bin/pip install -r requirements-mlx.txt

# 1. data (about 1 hour on an M2 laptop)
.venv/bin/python pagedoctor/make_pages.py --count 600                         # v1 pages
.venv/bin/python pagedoctor/make_pages.py --count 600 --version 2             # + new problem types
.venv/bin/python pagedoctor/make_pages.py --count 400 --version 3 --seed 31   # + varied DOM sizes
.venv/bin/python pagedoctor/serve_site.py --port 8900 &
.venv/bin/python pagedoctor/run_lighthouse.py --pages pagedoctor/data/pages.jsonl --workers 2
.venv/bin/python pagedoctor/run_lighthouse.py --pages pagedoctor/data/pages_v2.jsonl --workers 2
.venv/bin/python pagedoctor/run_lighthouse.py --pages pagedoctor/data/pages_v3.jsonl --workers 2
.venv/bin/python pagedoctor/run_lighthouse.py --urls pagedoctor/data/real_urls.txt --workers 2
.venv/bin/python pagedoctor/build_dataset.py

# 2. train (LoRA, ~1 hour on a 16 GB M2 Pro)
.venv-mlx/bin/python -m mlx_lm lora --config pagedoctor/lora_qwen3_1.7b.yaml   # trains v4; v1-v3 differed only in data and step count

# 3. evaluate
cd pagedoctor
../.venv-mlx/bin/python evaluate.py --model mlx-community/Qwen3-1.7B-4bit --prompt full --name base-1.7b
../.venv-mlx/bin/python evaluate.py --model mlx-community/Qwen3-1.7B-4bit --adapter adapters/qwen3-1.7b-v4 --name tuned-1.7b-v4 --batch 4
../.venv-mlx/bin/python evaluate.py --model mlx-community/Qwen3-4B-4bit --prompt full --name base-4b
# add --split test_real for the real-website test

# re-score saved answers after changing the reference rules (no model needed)
../.venv/bin/python evaluate.py --rescore --split test_real --name tuned-1.7b-v4

# before/after: synthetic pages (serve_site.py running), then real sites (needs mitmproxy + pillow in .venv-mitm)
../.venv/bin/python before_after.py --count 20 --name tuned-1.7b-v4 --tag _v4
# the 11 sites in the results table (the ids are a hash of each URL, so they match on any machine)
../.venv-mlx/bin/python real_before_after.py --tag _v4 --sites \
    real_072314d454 real_12b8823c60 real_1ab11d99cb real_2081699b18 \
    real_20df5c6d1c real_2b552f29ab real_1045b50dae real_722e9fae80 \
    real_90522d4134 real_e91d73cd9f real_c8683f51db

# 4. use it (from the repo root; ~35 s per URL: Lighthouse ~20 s, diagnosis ~10 s).
#    Skipped training? It downloads the published adapter from Hugging Face on first run.
cd .. && .venv-mlx/bin/python pagedoctor/doctor.py https://example.com --show-evidence
```

## Windows and Linux

Training and the default MLX route need an Apple Silicon Mac. Everything else (crawl, data,
Lighthouse, scoring, and using the trained model) works on Windows and Linux through the
**GGUF** copy of the model and [llama.cpp](https://github.com/ggml-org/llama.cpp):

```powershell
# one-time setup (Python 3.12+, Node 22+, Chrome)
python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
cd pagedoctor; npm install; cd ..
winget install llama.cpp          # Linux: download a release from GitHub; Mac: brew install llama.cpp
# download the model (1.1 GB): https://huggingface.co/vedantsrivastava42/pagemedic-qwen3-1.7b
hf download vedantsrivastava42/pagemedic-qwen3-1.7b pagemedic-qwen3-1.7b-Q4_K_M.gguf --local-dir .

# start the model (leave this window open)
llama-server -m pagemedic-qwen3-1.7b-Q4_K_M.gguf --jinja -c 8192

# in a second window: diagnose a page
.venv\Scripts\python pagedoctor\doctor.py https://example.com --server http://localhost:8080
# or score it on the test pages
cd pagedoctor; ..\.venv\Scripts\python evaluate.py --server http://localhost:8080 --split test_real --name gguf
```

The GGUF file is the same trained model, compressed to 4 bits in llama.cpp's format, so a few
answers can differ slightly from the Mac (MLX) version (on 8 real sites: 79% vs 85% problems F1,
96% vs 92% accessibility F1; no invented file paths). To train on Windows you would need an
NVIDIA GPU or a free Colab/Kaggle GPU; that route is not included here.

## Honest limits

- The reference answers are written by rules. The model learns to match a
  careful rule-based expert, not to beat one; its value is doing it from raw
  evidence in plain English, and generalising to real pages with check
  combinations the test pages don't have.
- Lighthouse numbers change between runs (network, CPU load). We use
  Lighthouse's simulated throttling, which is steadier than real throttling.
- Synthetic pages are simpler than real sites. The real-website test set is
  there to show how much of the skill carries over.
- The scorer checks problem tags, ranking, numbers and links, not every sentence. Spot checks still
  find small slips, e.g. on web.dev the model listed "LCP 3.0 s" under "Already good" (good is under
  2.5 s; the rule-written answer said "TBT 180 ms").
- "Biggest problem" on a real site is judged against Lighthouse's own savings estimates, which are
  themselves estimates. Two problems with close costs are a coin flip for any ranking.
- Real-site prompts are long. With batch 8 the 16 GB Mac ran out of GPU memory; use `--batch 2`.
- Content licences: Lighthouse output is Apache-2.0; page text comes from MDN
  (CC-BY-SA 2.5).
