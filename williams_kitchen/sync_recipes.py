"""Safely copy updated 01-*.md .. 21-*.md recipes into the HA add-on config directory.
Uses an atomic sync-in-progress marker so server.py never loads a partial batch.

Usage:
    python3 sync_recipes.py /path/to/recipes /config/williams_kitchen/recipes
"""
import os
import shutil
import sys
from pathlib import Path

from book import compile_book


def sync(src: Path, dst: Path) -> None:
    files = sorted(src.glob("[0-9][0-9]-*.md"))
    if len(files) < 21:
        raise SystemExit(f"Expected 21 recipes in {src}, found {len(files)}")
    # Validate before touching destination
    book = compile_book(src)
    dst.mkdir(parents=True, exist_ok=True)
    marker = dst.parent / "sync-in-progress"
    marker.write_text("syncing", encoding="utf-8")
    try:
        for p in files:
            target = dst / p.name
            tmp = target.with_suffix(".md.tmp")
            shutil.copy2(p, tmp)
            os.replace(tmp, target)
    finally:
        if marker.exists():
            marker.unlink()
    print(f"Synced {len(book)} verified US-unit recipes to {dst}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python3 sync_recipes.py <src_recipes_dir> <dst_recipes_dir>")
    sync(Path(sys.argv[1]), Path(sys.argv[2]))
