import argparse
import signal
import sys
import time
from urllib.robotparser import RobotFileParser

from downloader import download
from parser import parse
from frontier import URLFrontier
from urllib.parse import urljoin, urlparse
from saver import save_html, save_json, save_metadata
from url_utils import normalize_url
from hasher import content_hash
from state_manager import save_state, load_state

args_parser = argparse.ArgumentParser(description="Polite, resumable BFS crawler.")
args_parser.add_argument("--seed", default="https://quotes.toscrape.com")
args_parser.add_argument("--name", default="quotes_dataset", help="Dataset folder name.")
args_parser.add_argument("--max-depth", type=int, default=2)
args_parser.add_argument("--max-pages", type=int, default=0, help="Stop after this many saved pages (0 = no limit).")
args_parser.add_argument("--delay", type=float, default=1.0, help="Seconds to wait between requests.")
args_parser.add_argument("--scope", default="/", help="Only follow links whose path starts with this prefix.")
args_parser.add_argument("--skip-query-links", action="store_true", help="Ignore links that carry a query string (e.g. ?hl=ja language copies).")
args = args_parser.parse_args()

DATASET_NAME = args.name
SEEDS = [seed.strip() for seed in args.seed.split(",")]  # several start pages on one site
seed_url = SEEDS[0]
seed_domain = urlparse(seed_url).netloc
MAX_DEPTH = args.max_depth
SCOPES = [prefix.strip() for prefix in args.scope.split(",")]

robots = RobotFileParser(f"{urlparse(seed_url).scheme}://{seed_domain}/robots.txt")
robots.read()

visited, seen_hashes, frontier, page_counter = load_state(DATASET_NAME)
pages_saved = 0

if frontier.is_empty() and not visited:
    for seed in SEEDS:
        frontier.add(seed, 0)
    
def shutdown_handler(signum, frame):
    print("\nShutdown signal recieved. Saving state and exiting...")
    save_state(DATASET_NAME, visited, seen_hashes, frontier, page_counter)
    print("State saved. Exiting.")
    sys.exit(0)

signal.signal(signal.SIGINT, shutdown_handler)
signal.signal(signal.SIGTERM, shutdown_handler)

while not frontier.is_empty():
    
    url, depth = frontier.get()

    if url in visited:
        continue

    if not robots.can_fetch("*", url):
        print(f"Blocked by robots.txt, skipping {url}")
        continue

    if args.max_pages and pages_saved >= args.max_pages:
        print(f"Reached --max-pages {args.max_pages}. Saving state and stopping.")
        frontier.add(url, depth)
        break

    print(f"\n[{depth}] Crawling {url}")
    
    html = download(url)
    time.sleep(args.delay)

    if html is None:
        print("Download Failed")
        continue
    
    page_hash = content_hash(html)
    
    if page_hash in seen_hashes:
        print("Duplicate page detected, skipping.")
        continue
    
    seen_hashes.add(page_hash)
    
    visited.add(url)

    page_data, links = parse(html)
    
    save_html(html, page_counter, DATASET_NAME)
    save_json(page_data, page_counter, DATASET_NAME)
    save_metadata(page_counter, url, depth, DATASET_NAME)
    
    print(f"Saved as page_{page_counter:06d}")
    
    page_counter += 1
    pages_saved += 1

    save_state(DATASET_NAME, visited, seen_hashes, frontier, page_counter)
    
    if depth >= MAX_DEPTH:
            continue
    
    for link in links:

        normalized_url = normalize_url(url, link)
        parsed_url = urlparse(normalized_url)

        if parsed_url.netloc != seed_domain:
            continue

        if not any(parsed_url.path.startswith(prefix) for prefix in SCOPES):
            continue

        if args.skip_query_links and parsed_url.query:
            continue

        frontier.add(normalized_url, depth + 1)

save_state(DATASET_NAME, visited, seen_hashes, frontier, page_counter)
print(f"\nDone. Saved {pages_saved} pages this run into datasets/raw/{DATASET_NAME}/")
