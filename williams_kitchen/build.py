"""Serve the Williams Kitchen v2 (Claude luxury UI) static files. No CDN, no build step.

/ and /index.html  -> src/index.html (loads kitchen.css, kitchen.js, live.js)
/touch-test        -> src/touch-test.html (loads kitchen.css, kitchen.js, touch-test.js)
/kitchen.css, /kitchen.js, /live.js, /touch-test.js, /fonts/*, /img/*  -> files under src/
"""
import json
from pathlib import Path

from book import HERE

SRC = HERE / "src"
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".txt": "text/plain; charset=utf-8",
}
STATIC_FILES = {"kitchen.css", "kitchen.js", "live.js", "touch-test.js", "index.html", "touch-test.html"}
STATIC_DIRS = {"fonts", "img"}


def load(filename: str):
    return json.loads((HERE / filename).read_text(encoding="utf-8"))


def static_path(url_path: str) -> Path | None:
    """Map a URL path to a file inside src/, or None if it is not a static asset."""
    rel = url_path.lstrip("/")
    if not rel or ".." in rel or "\\" in rel:
        return None
    parts = rel.split("/")
    if len(parts) == 1 and parts[0] in STATIC_FILES:
        return SRC / parts[0]
    if len(parts) == 2 and parts[0] in STATIC_DIRS and parts[1] and not parts[1].startswith("."):
        p = SRC / parts[0] / parts[1]
        return p if p.suffix.lower() in STATIC_TYPES else None
    return None


def render(book=None, initial_state=None) -> bytes:
    return (SRC / "index.html").read_bytes()


def render_touch_test() -> bytes:
    return (SRC / "touch-test.html").read_bytes()
