"""
Page Doctor: diagnose any web page with Lighthouse and a small local model.

    .venv-mlx/bin/python pagedoctor/doctor.py https://example.com
    .venv-mlx/bin/python pagedoctor/doctor.py https://example.com --show-evidence
    python pagedoctor/doctor.py https://example.com --server http://localhost:8080   # Windows/Linux (GGUF)

Steps: run Lighthouse (mobile) -> build the evidence sheet -> the fine-tuned
model writes the diagnosis. Nothing leaves the machine except the page visit.
"""

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

from build_dataset import SYSTEM, evidence
from run_lighthouse import LHR_DIR, run_one

HF_REPO = "vedantsrivastava42/pagemedic-qwen3-1.7b"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--model", default="mlx-community/Qwen3-1.7B-4bit")
    parser.add_argument("--adapter", default="pagedoctor/adapters/qwen3-1.7b-v4",
                        help="local LoRA folder; if missing, the published one is downloaded from Hugging Face")
    parser.add_argument("--server", help="llama.cpp server URL (GGUF model) instead of MLX, e.g. http://localhost:8080")
    parser.add_argument("--show-evidence", action="store_true")
    args = parser.parse_args()

    page_id = "cli_" + hashlib.sha1(args.url.encode()).hexdigest()[:10]
    (LHR_DIR / f"{page_id}.json").unlink(missing_ok=True)
    print(f"Running Lighthouse on {args.url} ...", file=sys.stderr)
    _, status = run_one({"id": page_id, "url": args.url}, "")
    if status != "ok":
        sys.exit(f"Lighthouse failed: {status}")
    report = json.loads((LHR_DIR / f"{page_id}.json").read_text(encoding="utf-8"))
    sheet, _ = evidence(report)
    if args.show_evidence:
        print(sheet + "\n" + "-" * 60)

    started = time.time()
    if args.server:
        from server_model import ask
        answer = ask(args.server, SYSTEM, sheet)
    else:
        from mlx_lm import generate, load  # Apple Silicon only
        from mlx_lm.sample_utils import make_sampler
        adapter = args.adapter
        if not Path(adapter).exists():  # not trained on this machine: use the published adapter
            from huggingface_hub import snapshot_download
            print(f"Downloading the adapter from Hugging Face ({HF_REPO}) ...", file=sys.stderr)
            adapter = str(Path(snapshot_download(HF_REPO, allow_patterns=["mlx-adapter/*"])) / "mlx-adapter")
        model, tokenizer = load(args.model, adapter_path=adapter)
        prompt = tokenizer.apply_chat_template(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": sheet}],
            add_generation_prompt=True, enable_thinking=False, tokenize=False)
        answer = generate(model, tokenizer, prompt, max_tokens=1400, sampler=make_sampler(temp=0.0))
    print(re.sub(r"<think>.*?</think>", "", answer, flags=re.S).strip())
    print(f"\n(diagnosis written locally in {time.time() - started:.1f} s)", file=sys.stderr)


if __name__ == "__main__":
    main()
