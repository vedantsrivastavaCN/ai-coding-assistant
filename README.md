# AI Coding Assistant
An AI Engineering project to build a website generation model from open-source web development data.

## Project Goal

This project aims to:

- Crawl web development resources
- Build a clean training dataset
- Fine-tune an open-source coding LLM
- Deploy a website generation assistant

## Project Structure

```
website-llm/
│
├── crawler/
├── datasets/
├── docs/
├── notebooks/
├── scripts/
├── tests/
```

## Tech Stack

- Python
- Requests
- BeautifulSoup
- Git
- Hugging Face
- PyTorch (Later)
- Google Colab

## Current Status

✅ Project Setup Completed
✅ Crawler + cleaning pipeline run on real docs (MDN, react.dev, web.dev, Chrome Lighthouse docs)
✅ Two experiments built on the pipeline, both with measured results:

- [`pagedoctor/`](pagedoctor/README.md): a fine-tuned 1.7B model that reads a Lighthouse
  report and explains, locally, why a page is slow or hard to use and how to fix it.
- [`knowledge_exam/`](knowledge_exam/README.md): do small models know React 19 and new
  JavaScript APIs, and does fine-tuning or docs search (RAG) fix that?

## Get the docs data (run this first)

Crawled pages are not stored in git. Every experiment starts from these crawls, run from the
repo root. The crawler waits 1 second between requests and respects robots.txt, so this takes
a few hours; it can be stopped and resumed.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

# MDN web-dev guides: text for Page Doctor's practice pages (~1,500 pages)
.venv/bin/python crawler/crawler.py --name mdn_webdev \
  --seed https://developer.mozilla.org/en-US/docs/Learn_web_development \
  --scope /en-US/docs/Learn_web_development,/en-US/docs/Web/CSS,/en-US/docs/Web/HTML,/en-US/docs/Web/JavaScript \
  --max-depth 3 --max-pages 1500 --delay 1
.venv/bin/python scripts/run_pipeline.py --name mdn_webdev     # clean + filter -> datasets/final/mdn_webdev/

# react.dev + MDN JavaScript reference: for the knowledge exam
.venv/bin/python crawler/crawler.py --name react_docs \
  --seed https://react.dev/reference/react,https://react.dev/reference/react-dom,https://react.dev/blog/2025/10/01/react-19-2,https://react.dev/blog/2024/12/05/react-19,https://react.dev/learn \
  --scope /reference,/learn,/blog/2024,/blog/2025,/blog/2026 --max-depth 3 --max-pages 450 --delay 1 --skip-query-links
.venv/bin/python crawler/crawler.py --name mdn_js \
  --seed https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects,https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Operators,https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Statements \
  --scope /en-US/docs/Web/JavaScript/Reference --max-depth 2 --max-pages 1300 --delay 1 --skip-query-links
```

Then follow "Run it yourself" in [`pagedoctor/README.md`](pagedoctor/README.md) or
"How to run" in [`knowledge_exam/README.md`](knowledge_exam/README.md).

**What you can and can't reproduce.** Everything runs from this code, but expect *similar*
numbers, not identical ones: the docs sites and the 58 real websites change over time, Chrome
versions differ, and Lighthouse runs vary by a few points. Training needs an Apple Silicon Mac (MLX);
using the trained Page Doctor model also works on Windows and Linux (see its README). The trained model is at
[vedantsrivastava42/pagemedic-qwen3-1.7b](https://huggingface.co/vedantsrivastava42/pagemedic-qwen3-1.7b)
(Mac adapter + a GGUF file for Windows/Linux), and the exact data and model answers behind the
README numbers are at [vedantsrivastava42/pagemedic-data](https://huggingface.co/datasets/vedantsrivastava42/pagemedic-data).

## Author

Swaraj Sahay Verma
