"""
Make the repo packages and the crawler's bare imports
(`from frontier import URLFrontier`) importable in tests.

crawler/ goes at the END of sys.path: it contains crawler.py, which
would otherwise shadow the `crawler` package and run the crawl script.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))
sys.path.append(str(ROOT / "crawler"))
