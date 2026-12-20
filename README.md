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

## Author

Swaraj Sahay Verma
