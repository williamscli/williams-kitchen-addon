"""Render single-file HTML bundles for / and /touch-test with zero external CDN dependencies."""
import base64
import json
import sys
from pathlib import Path

from book import HERE, version


def load(filename: str):
    return json.loads((HERE / filename).read_text(encoding="utf-8"))


def _data_uri(src: Path, filename: str, mime: str) -> str:
    raw = (src / filename).read_bytes()
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def render(book: dict, initial_state: dict | None = None) -> bytes:
    src = HERE / "src"
    payload = {
        "book": book,
        "version": version(book),
        "routes": load("routes.json"),
        "initialState": initial_state or {},
    }
    css = (
        (src / "kitchen.css").read_text(encoding="utf-8")
        .replace("@meals", _data_uri(src, "meals.webp", "image/webp"))
        .replace("@regular", _data_uri(src, "400Regular.woff", "font/woff"))
        .replace("@bold", _data_uri(src, "700Bold.woff", "font/woff"))
        .replace("@sym_regular", _data_uri(src, "sym-400.woff", "font/woff"))
        .replace("@sym_bold", _data_uri(src, "sym-700.woff", "font/woff"))
    )
    js = (src / "kitchen.js").read_text(encoding="utf-8")
    # Prevent any recipe text from terminating the inline <script type="application/json"> tag
    safe_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    license_txt = (src / "OFL.txt").read_text(encoding="utf-8").replace("--", "—")
    html = (
        (src / "index.html").read_text(encoding="utf-8")
        .replace("/*CSS*/", css)
        .replace("/*LOGIC*/", js)
        .replace("/*DATA*/", safe_json)
        .replace("/*LICENSE*/", license_txt)
    )
    return html.encode("utf-8")


def render_touch_test() -> bytes:
    src = HERE / "src"
    html = (
        (src / "touch_test.html").read_text(encoding="utf-8")
        .replace("@regular", _data_uri(src, "400Regular.woff", "font/woff"))
        .replace("@bold", _data_uri(src, "700Bold.woff", "font/woff"))
    )
    return html.encode("utf-8")


if __name__ == "__main__":
    Path(sys.argv[1]).write_bytes(render(load("book.json")))
