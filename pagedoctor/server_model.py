"""
Ask the model through a llama.cpp server instead of MLX: the route for Windows and Linux
(it works on a Mac too). Start the server once with the published GGUF file:

    llama-server -m pagemedic-qwen3-1.7b-Q4_K_M.gguf --jinja -c 8192

then pass --server http://localhost:8080 to doctor.py or evaluate.py.
"""

import re

import requests


def ask(server, system, user, max_tokens=1400):
    response = requests.post(f"{server.rstrip('/')}/v1/chat/completions", timeout=600, json={
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0, "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},  # same as training: no <think> step
    })
    response.raise_for_status()
    text = response.json()["choices"][0]["message"]["content"]
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
