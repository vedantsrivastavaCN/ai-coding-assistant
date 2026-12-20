import json
import os
from frontier import URLFrontier

from pathlib import Path

STATE_DIR = Path(__file__).resolve().parent.parent / "datasets" / "state"


def state_file(dataset_name):
    """Each dataset keeps its own resume file, so crawls never overwrite each other."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return STATE_DIR / f"{dataset_name}.json"


def save_state(
    dataset_name,
    visited,
    seen_hashes,
    frontier,
    page_counter,
):
    state = {
        "page_counter": page_counter,
        "visited": list(visited),
        "seen_hashes": list(seen_hashes),
        "frontier": list(frontier.queue),
    }
    
    with open(state_file(dataset_name), "w", encoding="utf-8") as file:
        json.dump(
            state,
            file,
            indent=4,
            ensure_ascii=False,
        )

def load_state(dataset_name):
    if not os.path.exists(state_file(dataset_name)):
        return  (set(),
                set(),
                URLFrontier(),
                1
                )

    with open(state_file(dataset_name), "r", encoding="utf-8") as file:
        state = json.load(file)

    visited = set(state["visited"])
    seen_hashes = set(state["seen_hashes"])
    frontier = URLFrontier()
    for url, depth in state["frontier"]:
        frontier.add(url, depth)
    page_counter = state["page_counter"]

    return visited, seen_hashes, frontier, page_counter